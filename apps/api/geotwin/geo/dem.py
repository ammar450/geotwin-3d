"""Elevation grids: loading into the engineering CRS, gridding points, volumes, sampling."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from affine import Affine
from pyproj import CRS, Proj
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.warp import calculate_default_transform, reproject, transform_bounds

MAX_CELLS = 60_000_000


@dataclass
class Grid:
    z: np.ndarray  # float64, NaN where there is no data
    transform: Affine
    crs: CRS
    resampled: bool = False

    @property
    def cell_area(self) -> float:
        return abs(self.transform.a * self.transform.e)

    @property
    def resolution(self) -> float:
        return float(np.sqrt(self.cell_area))


def _limit(width: int, height: int) -> None:
    if width * height > MAX_CELLS:
        raise ValueError(
            f"The grid would have {width * height:,} cells (limit {MAX_CELLS:,}). "
            "Use a smaller area or a coarser resolution."
        )


def load(path: Path, crs: CRS, source_crs: str | None = None, band: int = 1) -> Grid:
    """Read a DEM in `crs`. No resampling happens when it already is in that CRS."""
    with rasterio.open(path) as src:
        declared = source_crs or (src.crs.to_wkt() if src.crs else None)
        if not declared:
            raise ValueError("The raster has no CRS")
        src_crs = CRS.from_user_input(declared)
        flat = src_crs.sub_crs_list[0] if src_crs.is_compound else src_crs
        north_up = src.transform.b == 0 and src.transform.d == 0
        if flat.equals(crs, ignore_axis_order=True) and north_up:
            _limit(src.width, src.height)
            z = src.read(band, masked=True).astype(np.float64).filled(np.nan)
            return Grid(z, src.transform, crs)
        t, w, h = calculate_default_transform(
            flat.to_wkt(), crs.to_wkt(), src.width, src.height, *src.bounds
        )
        _limit(w, h)
        z = np.full((h, w), np.nan)
        reproject(
            src.read(band, masked=True).astype(np.float64).filled(np.nan),
            z,
            src_transform=src.transform,
            src_crs=flat.to_wkt(),
            src_nodata=np.nan,
            dst_transform=t,
            dst_crs=crs.to_wkt(),
            dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
        return Grid(z, t, crs, resampled=True)


def align_to(grid: Grid, ref: Grid) -> Grid:
    """Bring a grid onto the cells of `ref`."""
    if grid.transform.almost_equals(ref.transform, 1e-9) and grid.z.shape == ref.z.shape:
        return grid
    out = np.full(ref.z.shape, np.nan)
    reproject(
        grid.z,
        out,
        src_transform=grid.transform,
        src_crs=grid.crs.to_wkt(),
        src_nodata=np.nan,
        dst_transform=ref.transform,
        dst_crs=ref.crs.to_wkt(),
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )
    return Grid(out, ref.transform, ref.crs, resampled=True)


def grid_points(
    xyz: np.ndarray, crs: CRS, cell: float, method: str = "mean"
) -> tuple[Grid, np.ndarray]:
    """Bin points into square cells. Empty cells stay empty: gaps are never invented."""
    if cell <= 0:
        raise ValueError("The cell size must be positive")
    x0, y1 = np.floor(xyz[:, 0].min() / cell) * cell, np.ceil(xyz[:, 1].max() / cell) * cell
    w = int((xyz[:, 0].max() - x0) // cell) + 1
    h = int((y1 - xyz[:, 1].min()) // cell) + 1
    _limit(w, h)
    col = np.minimum(((xyz[:, 0] - x0) / cell).astype(np.int64), w - 1)
    row = np.clip(((y1 - xyz[:, 1]) / cell).astype(np.int64), 0, h - 1)
    flat = row * w + col
    count = np.bincount(flat, minlength=w * h)
    if method == "mean":
        with np.errstate(invalid="ignore", divide="ignore"):
            z = np.bincount(flat, weights=xyz[:, 2], minlength=w * h) / count
    elif method in ("min", "max"):
        z = np.full(w * h, np.inf if method == "min" else -np.inf)
        (np.minimum if method == "min" else np.maximum).at(z, flat, xyz[:, 2])
    else:
        raise ValueError(f"Unknown gridding method: {method}")
    z[count == 0] = np.nan
    return Grid(z.reshape(h, w), Affine(cell, 0, x0, 0, -cell, y1), crs), count.reshape(h, w)


def coverage(geometry: dict[str, Any], grid: Grid) -> np.ndarray:
    """Fraction of every cell inside the polygon, by 5x5 supersampling where affordable."""
    h, w = grid.z.shape
    f = 5 if h * w <= 4_000_000 else 1
    mask = rasterize(
        [geometry],
        out_shape=(h * f, w * f),
        transform=grid.transform * Affine.scale(1 / f),
        dtype="uint8",
    )
    if f == 1:
        return mask.astype(np.float64)
    return mask.reshape(h, f, w, f).mean((1, 3), dtype=np.float64)


def volume_between(
    top: np.ndarray, base: np.ndarray | float, weight: np.ndarray, cell_area: float
) -> dict[str, Any]:
    """Volumes above and below a base. Cells without data are excluded and counted."""
    dz = top - base
    inside = weight > 0
    valid = inside & np.isfinite(dz)
    if not valid.any():
        raise ValueError("There is no elevation data inside the selected area")
    v = dz[valid] * weight[valid] * cell_area
    area = float(weight[inside].sum() * cell_area)
    covered = float(weight[valid].sum() * cell_area)
    return {
        "above_m3": float(v[v > 0].sum()),
        "below_m3": float(-v[v < 0].sum()),
        "net_m3": float(v.sum()),
        "area_m2": area,
        "data_coverage": covered / area,
        "dz_min_m": float(dz[valid].min()),
        "dz_max_m": float(dz[valid].max()),
        "dz_mean_m": float(np.average(dz[valid], weights=weight[valid])),
    }


def perimeter_plane(grid: Grid, ring: np.ndarray) -> tuple[np.ndarray, float]:
    """Least-squares plane through the elevations along a polygon's edge, and its RMSE."""
    pts = densify(ring, grid.resolution)
    z = sample(grid, pts[:, :2])
    ok = np.isfinite(z)
    if ok.sum() < 3:
        raise ValueError("There is not enough elevation data along the edge of the area")
    c = pts[ok, :2].mean(0)
    a = np.column_stack([pts[ok, :2] - c, np.ones(ok.sum())])
    coef, *_ = np.linalg.lstsq(a, z[ok], rcond=None)
    rmse = float(np.sqrt(((a @ coef - z[ok]) ** 2).mean()))
    h, w = grid.z.shape
    cols, rows = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    t = grid.transform
    x, y = t.a * cols + t.b * rows + t.c, t.d * cols + t.e * rows + t.f
    return coef[0] * (x - c[0]) + coef[1] * (y - c[1]) + coef[2], rmse


def sample(grid: Grid, xy: np.ndarray) -> np.ndarray:
    """Bilinear interpolation between cell centres; NaN if any contributing cell is empty."""
    col, row = ~grid.transform * (xy[:, 0], xy[:, 1])
    h, w = grid.z.shape
    inside = (col >= 0) & (col <= w) & (row >= 0) & (row <= h)
    c = np.clip(np.asarray(col) - 0.5, 0, w - 1)
    r = np.clip(np.asarray(row) - 0.5, 0, h - 1)
    c0, r0 = np.minimum(c.astype(int), max(w - 2, 0)), np.minimum(r.astype(int), max(h - 2, 0))
    c1, r1 = np.minimum(c0 + 1, w - 1), np.minimum(r0 + 1, h - 1)
    fc, fr = c - c0, r - r0
    out = np.zeros(len(xy))
    for rr, cc, wt in (
        (r0, c0, (1 - fr) * (1 - fc)),
        (r0, c1, (1 - fr) * fc),
        (r1, c0, fr * (1 - fc)),
        (r1, c1, fr * fc),
    ):
        used = wt > 1e-12
        out[used] += wt[used] * grid.z[rr[used], cc[used]]
    out[~inside] = np.nan
    return out


def densify(line: np.ndarray, step: float, limit: int = 20_000) -> np.ndarray:
    """Insert points along a polyline, keeping its vertices."""
    line = np.asarray(line, dtype=np.float64)
    seg = np.linalg.norm(np.diff(line[:, :2], axis=0), axis=1)
    step = max(step, float(seg.sum()) / limit)
    out = [line[:1]]
    for a, b, length in zip(line[:-1], line[1:], seg, strict=True):
        n = max(1, int(np.ceil(length / step)))
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.vstack(out)


def grid_to_ground(crs: CRS, lon: float, lat: float) -> float:
    """Projection scale factor: grid length divided by ellipsoid length."""
    return float(np.sqrt(Proj(crs).get_factors(lon, lat).areal_scale))


def write_cog(grid: Grid, path: Path) -> None:
    profile = {
        "driver": "COG",
        "height": grid.z.shape[0],
        "width": grid.z.shape[1],
        "count": 1,
        "dtype": "float32",
        "crs": grid.crs.to_wkt(),
        "transform": grid.transform,
        "nodata": -9999.0,
        "compress": "DEFLATE",
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(np.where(np.isfinite(grid.z), grid.z, -9999.0).astype("float32"), 1)


def bounds_wgs84(grid: Grid) -> list[float]:
    h, w = grid.z.shape
    b = rasterio.transform.array_bounds(h, w, grid.transform)
    return list(transform_bounds(grid.crs.to_wkt(), "EPSG:4326", *b))
