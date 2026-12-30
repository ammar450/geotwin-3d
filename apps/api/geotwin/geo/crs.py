"""CRS parsing and transformation with explicit accuracy and vertical-datum reporting.

Nothing in here guesses a CRS. Callers pass one or get an error.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import CRSError
from pyproj.transformer import TransformerGroup

GEOD = Geod(ellps="WGS84")


class UnknownCRS(ValueError):
    """Raised when an operation needs a CRS and the data has none."""


@lru_cache(maxsize=128)
def parse_crs(value: str) -> CRS:
    """Accepts WKT, PROJJSON, 'EPSG:25833', bare codes '25833' and compounds '25833+7837'."""
    value = value.strip()
    if re.fullmatch(r"\d+(\+\d+)?", value):
        value = f"EPSG:{value}"
    try:
        return CRS.from_user_input(value)
    except (CRSError, ValueError) as e:
        raise ValueError(f"Unrecognised CRS: {value[:80]}") from e


def is_real(crs: CRS | None) -> bool:
    """Engineering/local CRSs carry no position on Earth, so they count as 'no CRS'."""
    return crs is not None and not crs.is_engineering


def describe(wkt: str | None) -> dict[str, Any] | None:
    if not wkt:
        return None
    crs = parse_crs(wkt)
    horizontal = horizontal_part(crs)
    return {
        "name": crs.name,
        "epsg": horizontal.to_epsg(min_confidence=70),
        "projected": horizontal.is_projected,
        "horizontal_unit": horizontal.axis_info[0].unit_name if horizontal.axis_info else None,
        "vertical": vertical_name(crs),
        "vertical_unit_to_m": vertical_unit(crs),
    }


def horizontal_part(crs: CRS) -> CRS:
    if crs.is_compound:
        return crs.sub_crs_list[0]
    return crs


def vertical_name(crs: CRS) -> str | None:
    if crs.is_compound and len(crs.sub_crs_list) > 1:
        return crs.sub_crs_list[1].name
    if crs.is_geocentric or (crs.is_geographic and len(crs.axis_info) == 3):
        return "ellipsoidal"
    return None


def vertical_unit(crs: CRS) -> float:
    """Metres per height unit. 2D CRSs say nothing, so the horizontal unit is the convention."""
    if crs.is_compound and len(crs.sub_crs_list) > 1:
        return crs.sub_crs_list[1].axis_info[0].unit_conversion_factor
    if len(crs.axis_info) == 3:
        return crs.axis_info[2].unit_conversion_factor
    if crs.is_projected:
        return crs.axis_info[0].unit_conversion_factor
    return 1.0


def require_metric(epsg: int | None) -> CRS:
    if not epsg:
        raise UnknownCRS("The project has no engineering CRS. Set one in the project settings.")
    crs = parse_crs(str(epsg))
    if not crs.is_projected:
        raise ValueError("The engineering CRS must be a projected CRS")
    if abs(crs.axis_info[0].unit_conversion_factor - 1) > 1e-9:
        raise ValueError("The engineering CRS must use metres")
    return crs


def suggest_metric_epsg(lon: float, lat: float) -> int:
    """UTM zone covering a point. Offered to the user, never applied silently."""
    zone = min(60, int((lon + 180) // 6) + 1)
    return (32600 if lat >= 0 else 32700) + zone


@dataclass
class ToGeographic:
    """Source XYZ -> lon, lat (WGS84) and ellipsoidal-style height in metres."""

    crs: CRS
    vertical_offset_m: float = 0.0
    _t: Transformer = field(init=False)
    _zf: float = field(init=False)

    def __post_init__(self) -> None:
        self._geocentric = self.crs.is_geocentric
        source = self.crs if self._geocentric else horizontal_part(self.crs)
        if not self._geocentric and len(source.axis_info) == 3:
            source = source.to_2d()
        target = "EPSG:4979" if self._geocentric else "EPSG:4326"
        self._t = Transformer.from_crs(source, target, always_xy=True)
        self._zf = 1.0 if self._geocentric else vertical_unit(self.crs)

    def __call__(self, xyz: np.ndarray) -> np.ndarray:
        xyz = np.asarray(xyz, dtype=np.float64).reshape(-1, 3)
        if self._geocentric:
            lon, lat, h = self._t.transform(xyz[:, 0], xyz[:, 1], xyz[:, 2])
        else:
            lon, lat = self._t.transform(xyz[:, 0], xyz[:, 1])
            h = xyz[:, 2] * self._zf
        out = np.column_stack([lon, lat, np.asarray(h) + self.vertical_offset_m])
        # The range check matters: PROJ passes metres through a degree CRS without complaint.
        if (
            not np.isfinite(out).all()
            or np.abs(out[:, 0]).max(initial=0) > 180.0001
            or np.abs(out[:, 1]).max(initial=0) > 90.0001
        ):
            raise ValueError("Some coordinates fall outside the area where the CRS is defined")
        return out


@lru_cache(maxsize=1)
def _ecef() -> Transformer:
    return Transformer.from_crs("EPSG:4979", "EPSG:4978", always_xy=True)


def geographic_to_ecef(llh: np.ndarray) -> np.ndarray:
    llh = np.asarray(llh, dtype=np.float64).reshape(-1, 3)
    return np.column_stack(_ecef().transform(llh[:, 0], llh[:, 1], llh[:, 2]))


def ecef_to_geographic(xyz: np.ndarray) -> np.ndarray:
    xyz = np.asarray(xyz, dtype=np.float64).reshape(-1, 3)
    return np.column_stack(_ecef().transform(xyz[:, 0], xyz[:, 1], xyz[:, 2], direction="INVERSE"))


def geographic_to(crs: CRS, llh: np.ndarray) -> np.ndarray:
    """lon, lat, h -> CRS XY with the height passed through in metres."""
    llh = np.asarray(llh, dtype=np.float64).reshape(-1, 3)
    t = Transformer.from_crs("EPSG:4326", horizontal_part(crs), always_xy=True)
    x, y = t.transform(llh[:, 0], llh[:, 1])
    out = np.column_stack([x, y, llh[:, 2]])
    if not np.isfinite(out).all():
        raise ValueError("The geometry lies outside the area where the engineering CRS is defined")
    return out


def enu_frame(lon: float, lat: float, h: float) -> np.ndarray:
    """4x4 matrix taking local east-north-up metres to ECEF."""
    lam, phi = np.radians([lon, lat])
    sl, cl, sp, cp = np.sin(lam), np.cos(lam), np.sin(phi), np.cos(phi)
    m = np.eye(4)
    m[:3, 0] = [-sl, cl, 0]
    m[:3, 1] = [-sp * cl, -sp * sl, cp]
    m[:3, 2] = [cp * cl, cp * sl, sp]
    m[:3, 3] = geographic_to_ecef(np.array([[lon, lat, h]]))[0]
    return m


def operation_info(source: CRS, target: str = "EPSG:4326") -> dict[str, Any]:
    """Which coordinate operation PROJ uses, and how good it says the operation is."""
    group = TransformerGroup(horizontal_part(source), target, always_xy=True)
    info: dict[str, Any] = {"target": target, "best_available": group.best_available}
    if group.transformers:
        t = group.transformers[0]
        info |= {
            "operation": t.description,
            "accuracy_m": t.accuracy if t.accuracy is not None and t.accuracy >= 0 else None,
            "ballpark": "ballpark" in t.description.lower(),
        }
    return info


def linearise(to_ecef: Any, anchor: np.ndarray, corners: np.ndarray) -> tuple[np.ndarray, float]:
    """Affine approximation of a curved mapping around `anchor`, and its worst corner error (m).

    A rigid model has a single matrix, whereas a map projection bends. The returned error tells
    users how much that costs over the extent of their model.
    """
    step = np.vstack([anchor, anchor + np.eye(3), anchor - np.eye(3)])
    e = to_ecef(step)
    m = np.eye(4)
    m[:3, :3] = ((e[1:4] - e[4:7]) / 2).T
    m[:3, 3] = e[0]
    predicted = (corners - anchor) @ m[:3, :3].T + m[:3, 3]
    return m, float(np.linalg.norm(predicted - to_ecef(corners), axis=1).max())
