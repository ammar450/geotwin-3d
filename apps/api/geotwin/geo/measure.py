"""Interactive measurements from lon/lat/height vertices.

3D lengths use ECEF chords (exact, projection-free). Ground lengths and areas are ellipsoidal.
Grid values in the project's engineering CRS are reported beside them, because site plans use them.
"""

from itertools import pairwise
from typing import Any

import numpy as np
from pyproj import CRS

from .crs import GEOD, enu_frame, geographic_to, geographic_to_ecef
from .dem import grid_to_ground


def _vertices(coords: list[list[float]], minimum: int) -> np.ndarray:
    a = np.array([[*c, 0.0][:3] for c in coords], dtype=np.float64)
    if len(a) < minimum:
        raise ValueError(f"At least {minimum} points are required")
    if not np.isfinite(a).all() or (np.abs(a[:, 0]) > 180).any() or (np.abs(a[:, 1]) > 90).any():
        raise ValueError("Coordinates must be longitude, latitude and height")
    return a


def distance(coords: list[list[float]], crs: CRS | None) -> dict[str, Any]:
    p = _vertices(coords, 2)
    e = geographic_to_ecef(p)
    seg3d = np.linalg.norm(np.diff(e, axis=0), axis=1)
    _, _, ground = GEOD.inv(p[:-1, 0], p[:-1, 1], p[1:, 0], p[1:, 1])
    dh = np.diff(p[:, 2])
    out: dict[str, Any] = {
        "length_3d_m": float(seg3d.sum()),
        "length_ground_m": float(np.sum(ground)),
        "height_difference_m": float(p[-1, 2] - p[0, 2]),
        "segments": [
            {"length_3d_m": float(a), "length_ground_m": float(b), "height_difference_m": float(c)}
            for a, b, c in zip(seg3d, ground, dh, strict=True)
        ],
    }
    if crs is not None:
        g = geographic_to(crs, p)
        out["length_grid_m"] = float(np.linalg.norm(np.diff(g[:, :2], axis=0), axis=1).sum())
        out["grid_scale_factor"] = grid_to_ground(crs, *p[:, :2].mean(0))
    return out


def area(coords: list[list[float]], crs: CRS | None) -> dict[str, Any]:
    p = _vertices(coords, 3)
    # Exact comparison: a tolerance in degrees would swallow metres of a small outline.
    if np.array_equal(p[0], p[-1]) and len(p) > 3:
        p = p[:-1]
    ring = np.vstack([p, p[:1]])
    ground, perimeter = GEOD.polygon_area_perimeter(p[:, 0], p[:, 1])
    # Newell's method: area of the best planar surface through the 3D vertices.
    m = enu_frame(*p.mean(0))
    local = (geographic_to_ecef(p) - m[:3, 3]) @ m[:3, :3]
    surface = np.linalg.norm(np.cross(local, np.roll(local, -1, axis=0)).sum(0)) / 2
    out: dict[str, Any] = {
        "area_ground_m2": abs(float(ground)),
        "area_surface_m2": float(surface),
        "perimeter_ground_m": float(perimeter),
        "perimeter_3d_m": float(
            np.linalg.norm(np.diff(geographic_to_ecef(ring), axis=0), axis=1).sum()
        ),
    }
    if crs is not None:
        from shapely import Polygon

        poly = Polygon(geographic_to(crs, ring)[:, :2])
        if not poly.is_valid:
            raise ValueError("The outline crosses itself, so its area is undefined")
        out["area_grid_m2"] = float(poly.area)
        out["grid_scale_factor"] = grid_to_ground(crs, *p[:, :2].mean(0))
    return out


def height(coords: list[list[float]], crs: CRS | None) -> dict[str, Any]:
    d = distance(coords[:1] + coords[-1:], crs)
    run = d["length_ground_m"]
    d["slope_deg"] = float(np.degrees(np.arctan2(d["height_difference_m"], run)))
    return d


def points_to_polyline(pts: np.ndarray, line: np.ndarray) -> np.ndarray:
    """Exact 3D distance from points to a polyline (or to a single vertex)."""
    if len(line) == 1:
        return np.linalg.norm(pts - line[0], axis=1)
    best = np.full(len(pts), np.inf)
    for a, b in pairwise(line):
        ab = b - a
        t = np.clip(((pts - a) @ ab) / max(float(ab @ ab), 1e-18), 0, 1)
        best = np.minimum(best, np.linalg.norm(pts - (a + t[:, None] * ab), axis=1))
    return best
