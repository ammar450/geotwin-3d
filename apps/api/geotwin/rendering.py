"""Turn normalised data plus a CRS into artefacts a client can place on the globe."""

import gc
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from numpy.lib.format import open_memmap

from .geo import tiles3d, transform
from .geo.crs import (
    ToGeographic,
    enu_frame,
    geographic_to_ecef,
    linearise,
    operation_info,
    parse_crs,
)
from .storage import reset_dir

CHUNK = 1_000_000
Progress = Callable[[float, str], None]


def corners(b: list[float]) -> np.ndarray:
    lo, hi = np.array(b[:3]), np.array(b[3:])
    return np.array(
        [
            [(lo, hi)[i][0], (lo, hi)[j][1], (lo, hi)[k][2]]
            for i in (0, 1)
            for j in (0, 1)
            for k in (0, 1)
        ]
    )


class Placement:
    """source coordinates -> lon, lat, height for one dataset version."""

    def __init__(self, crs_wkt: str, matrix: Any, vertical_offset: float) -> None:
        self.crs = parse_crs(crs_wkt)
        self.matrix = None if matrix is None else transform.validate(matrix)
        self.to_llh = ToGeographic(self.crs, vertical_offset)

    def __call__(self, xyz: np.ndarray) -> np.ndarray:
        return self.to_llh(xyz if self.matrix is None else transform.apply(self.matrix, xyz))

    def ecef(self, xyz: np.ndarray) -> np.ndarray:
        return geographic_to_ecef(self(xyz))

    def bounds(self, b: list[float]) -> list[float]:
        """Geographic bounds. Edges are sampled because projected edges are curved."""
        lo, hi = np.array(b[:3]), np.array(b[3:])
        t = np.linspace(0, 1, 9)
        g = np.array([[x, y, z] for x in t for y in t for z in (0, 1)])
        llh = self(lo + g * (hi - lo))
        return [*llh.min(0).tolist(), *llh.max(0).tolist()]


def pointcloud(norm: Path, out: Path, meta: dict, place: Placement, progress: Progress) -> dict:
    n = int(meta["points"])
    src = np.load(norm / "xyz.npy", mmap_mode="r")[:n]
    b = place.bounds(meta["bounds"])
    frame = enu_frame((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, b[2])
    tmp = norm / "enu.npy"
    enu = open_memmap(tmp, "w+", "<f8", (n, 3))
    height = np.empty(n, dtype="<f4")
    for i in range(0, n, CHUNK):
        llh = place(np.asarray(src[i : i + CHUNK]))
        enu[i : i + CHUNK] = (geographic_to_ecef(llh) - frame[:3, 3]) @ frame[:3, :3]
        height[i : i + CHUNK] = llh[:, 2]
        progress(0.3 * min(1, (i + CHUNK) / n), "Transforming coordinates")

    def opt(name: str) -> Any:
        p = norm / f"{name}.npy"
        return np.load(p, mmap_mode="r")[:n] if p.exists() else None

    props: dict[str, Any] = {"Elevation": height}
    for key, name in (("Classification", "cls"), ("Intensity", "intensity")):
        arr = opt(name)
        if arr is not None:
            props[key] = arr
    info = tiles3d.write_pointcloud(
        out / "tiles", enu, frame, opt("rgb"), props, lambda p, m: progress(0.3 + 0.7 * p, m)
    )
    del enu
    gc.collect()  # the recursive tiler leaves a cycle that keeps the file mapped
    tmp.unlink(missing_ok=True)
    return {
        "tileset": "tiles/tileset.json",
        "bounds": b,
        "tiles": info["tiles"],
        "properties": list(props),
    }


def mesh_matrix(meta: dict, place: Placement) -> tuple[np.ndarray, float]:
    """Matrix from mesh.npz coordinates to ECEF and the worst deviation it causes."""
    origin = np.array(meta["origin"])
    c = corners(meta["bounds"]) - origin
    anchor = (c.min(0) + c.max(0)) / 2
    m, error = linearise(lambda p: place.ecef(p + origin), anchor, c)
    shift = np.eye(4)
    shift[:3, 3] = -anchor
    return m @ shift, error


def mesh(norm: Path, out: Path, meta: dict, place: Placement, progress: Progress) -> dict:
    m, error = mesh_matrix(meta, place)
    c = corners(meta["bounds"]) - np.array(meta["origin"])
    glb = (out / "model.glb").read_bytes()
    tiles3d.write_model_tileset(reset_dir(out / "tiles"), glb, c.min(0), c.max(0), m)
    progress(1.0, "Placed the model")
    return {
        "tileset": "tiles/tileset.json",
        "bounds": place.bounds(meta["bounds"]),
        "placement_error_m": error,
    }


def render(
    kind: str,
    norm: Path,
    out: Path,
    meta: dict,
    crs_wkt: str,
    matrix: Any,
    vertical_offset: float,
    progress: Progress,
) -> dict[str, Any]:
    """Artefacts for everything except vector features, which live in the database."""
    place = Placement(crs_wkt, matrix, vertical_offset)
    out.mkdir(parents=True, exist_ok=True)
    if kind == "pointcloud":
        reset_dir(out / "tiles")
        info = pointcloud(norm, out, meta, place, progress)
    elif kind == "mesh":
        info = mesh(norm, out, meta, place, progress)
    elif kind == "raster":
        if matrix is not None:
            raise ValueError("Rasters cannot be moved with a 3D transform. Re-export them instead.")
        import rasterio

        with rasterio.Env(IGNORE_COG_LAYOUT_BREAK="YES"), rasterio.open(norm / "raster.tif") as s:
            current = s.crs.to_wkt() if s.crs else None
        if current is None or not parse_crs(current).equals(place.crs):
            with rasterio.open(norm / "raster.tif", "r+", IGNORE_COG_LAYOUT_BREAK="YES") as s:
                s.crs = crs_wkt
        info = {"bounds": place.bounds(meta["bounds"]), "xyz_tiles": True}
    elif kind == "tiles3d":
        info = {"tileset": meta["tileset"], "bounds": meta["bounds"]}
    else:
        info = {"bounds": place.bounds(meta["bounds"]) if meta.get("bounds") else None}
    info["operation"] = operation_info(place.crs)
    return info


def load_components(norm: Path) -> list[dict[str, Any]]:
    p = norm / "components.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else []
