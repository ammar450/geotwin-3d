"""Background tools working on elevation models and point clouds."""

import json
import uuid
from datetime import UTC, datetime
from itertools import pairwise
from typing import Annotated, Any, Literal

import numpy as np
import shapely
from pydantic import Field

from ..geo import change, dem, tiles3d, transform
from ..geo.crs import enu_frame, geographic_to_ecef
from ..geo.measure import points_to_polyline
from ..geo.registration import register, subsample, typical_spacing
from ..geometry import collection, feature, from_db, parse_geometry
from ..models import Asset, Dataset, DatasetVersion
from ..rendering import Placement, corners
from ..storage import reset_dir, version_dir
from .base import Env, Output, Params, tool

COMPARE_LIMIT = 4_000_000
Geo = dict[str, Any]
Positive = Annotated[float, Field(gt=0, le=1e6)]


def _polygon(env: Env, data: Geo) -> tuple[dict[str, Any], np.ndarray]:
    """Polygon in the engineering CRS as GeoJSON plus its outer ring."""
    g = parse_geometry(data, "Polygon")
    p = shapely.transform(g, lambda c: env.to_metric(c)[:, :2])
    return shapely.geometry.mapping(p), np.asarray(p.exterior.coords)


def _bbox(xy: np.ndarray, pad: float = 0) -> np.ndarray:
    return np.array([xy[:, :2].min(0) - pad, xy[:, :2].max(0) + pad])


# --- Profiles and sections -----------------------------------------------------------------------


class ProfileParams(Params):
    dataset_ids: list[uuid.UUID] = Field(min_length=1, max_length=4)
    line: Geo
    step_m: Positive | None = None
    # Point clouds only: points within this distance of the line are used.
    half_width_m: Positive = 0.5


@tool(
    "profile",
    "Elevation profile",
    "Heights along a line from DEMs or point clouds",
    ProfileParams,
    capability="profile",
)
def profile(env: Env, p: ProfileParams) -> Output:
    line = env.to_metric(parse_geometry(p.line, "LineString").coords)
    total = float(np.linalg.norm(np.diff(line[:, :2], axis=0), axis=1).sum())
    if total == 0:
        raise ValueError("The line has no length")
    series, versions, warnings = [], [], []
    values: dict[str, Any] = {"length_m": total}
    for i, did in enumerate(p.dataset_ids):
        ds, v = env.dataset(did, "profile")
        versions.append(v)
        if ds.kind == "raster":
            g = env.grid(ds, v)
            step = p.step_m or max(g.resolution, total / 2000)
            pts = dem.densify(line, step)
            z = dem.sample(g, pts[:, :2])
        else:
            cloud = env.points(ds, v, _bbox(line, p.half_width_m))
            station, offset = _stationing(cloud[:, :2], line[:, :2])
            near = np.abs(offset) <= p.half_width_m
            # Aim for about eight points per station, so sparse scans do not look full of gaps.
            step = p.step_m or max(total / 500, 0.05, 8 * total / max(int(near.sum()), 1))
            pts = dem.densify(line, min(step, total))
            z = np.full(len(pts), np.nan)
            st = _stations(pts)
            idx = np.clip(np.searchsorted(st, station[near] - step / 2), 0, len(st) - 1)
            order = np.argsort(idx)
            groups, starts = np.unique(idx[order], return_index=True)
            for k, zz in zip(groups, np.split(cloud[near, 2][order], starts[1:]), strict=True):
                z[k] = np.median(zz)
        st = _stations(pts)
        ok = np.isfinite(z)
        if not ok.any():
            raise ValueError(f"Dataset '{ds.name}' has no heights along the line")
        if ok.mean() < 1:
            warnings.append(f"'{ds.name}' has gaps along {1 - ok.mean():.0%} of the line.")
        up = np.diff(z[ok])
        key = f"{ds.name}" if len(p.dataset_ids) > 1 else "profile"
        values[key] = {
            "min_m": float(z[ok].min()),
            "max_m": float(z[ok].max()),
            "climb_m": float(up[up > 0].sum()),
            "descent_m": float(-up[up < 0].sum()),
        }
        series.append(
            {
                "name": ds.name,
                "x": st.tolist(),
                "y": [float(a) if np.isfinite(a) else None for a in z],
            }
        )
        env.progress((i + 1) / len(p.dataset_ids), ds.name)
    return Output(
        values,
        {"length_m": "m", "heights": "m"},
        collection([feature(p.line, role="profile")]),
        {"kind": "line", "x_label": "Distance (m)", "y_label": "Height (m)", "lines": series},
        warnings + env.height_warnings(*versions),
        datasets=versions,
    )


def _stations(pts: np.ndarray) -> np.ndarray:
    return np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(pts[:, :2], axis=0), axis=1))])


def _stationing(xy: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distance along a polyline and signed offset from it (left positive), per point."""
    best, station, side = np.full(len(xy), np.inf), np.zeros(len(xy)), np.zeros(len(xy))
    at = 0.0
    for a, b in pairwise(line):
        d = b - a
        length = float(np.hypot(*d))
        if length == 0:
            continue
        u = d / length
        t = np.clip((xy - a) @ u, 0, length)
        rel = xy - (a + t[:, None] * u)
        dist = np.hypot(rel[:, 0], rel[:, 1])
        hit = dist < best
        best[hit], station[hit] = dist[hit], at + t[hit]
        side[hit] = np.where(u[0] * rel[hit, 1] - u[1] * rel[hit, 0] < 0, -1, 1)
        at += length
    return station, best * side


class SectionParams(Params):
    dataset_id: uuid.UUID
    line: Geo
    thickness_m: Positive = 0.5


@tool(
    "cross_section",
    "Cross-section",
    "Points in a vertical slice, unrolled along the line",
    SectionParams,
    capability="cross_section",
)
def cross_section(env: Env, p: SectionParams) -> Output:
    ds, v = env.dataset(p.dataset_id, "cross_section")
    line = env.to_metric(parse_geometry(p.line, "LineString").coords)[:, :2]
    pts = env.points(ds, v, _bbox(line, p.thickness_m))
    station, offset = _stationing(pts[:, :2], line)
    length = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
    inside = (np.abs(offset) <= p.thickness_m / 2) & (station > 0) & (station < length)
    if not inside.any():
        raise ValueError("There are no points in the slice")
    s, z = station[inside], pts[inside, 2]
    pick = np.arange(0, len(s), max(1, len(s) // 20_000))
    return Output(
        {
            "points": int(inside.sum()),
            "length_m": length,
            "z_min_m": float(z.min()),
            "z_max_m": float(z.max()),
            "height_range_m": float(np.ptp(z)),
        },
        {"length_m": "m", "heights": "m"},
        collection([feature(p.line, role="section")]),
        {
            "kind": "scatter",
            "x_label": "Distance (m)",
            "y_label": "Height (m)",
            "lines": [
                {"name": ds.name, "x": s[pick].round(4).tolist(), "y": z[pick].round(4).tolist()}
            ],
        },
        [f"The chart shows {len(pick):,} of {int(inside.sum()):,} points."]
        if len(pick) < inside.sum()
        else [],
        datasets=[v],
    )


# --- Volumes -------------------------------------------------------------------------------------


class VolumeParams(Params):
    dataset_id: uuid.UUID
    area: Geo
    base: Literal["perimeter_plane", "lowest_edge", "fixed"] = "perimeter_plane"
    base_height_m: float | None = None


@tool(
    "volume",
    "Volume",
    "Stockpile or pit volume of a DEM against a base surface",
    VolumeParams,
    capability="volume",
)
def volume(env: Env, p: VolumeParams) -> Output:
    ds, v = env.dataset(p.dataset_id, "volume")
    g = env.grid(ds, v)
    poly, ring = _polygon(env, p.area)
    values: dict[str, Any] = {}
    base: np.ndarray | float
    if p.base == "fixed":
        if p.base_height_m is None:
            raise ValueError("Give a base height")
        base = p.base_height_m
    elif p.base == "lowest_edge":
        z = dem.sample(g, dem.densify(ring, g.resolution)[:, :2])
        if not np.isfinite(z).any():
            raise ValueError("There is no elevation data along the edge of the area")
        base = float(np.nanmin(z))
    else:
        base, values["base_plane_rmse_m"] = dem.perimeter_plane(g, ring)
    env.progress(0.5, "Integrating")
    values |= dem.volume_between(g.z, base, dem.coverage(poly, g), g.cell_area)
    if not isinstance(base, np.ndarray):
        values["base_height_m"] = base
    warnings = _volume_warnings(values, g, env.survey_accuracy(ds))
    return Output(
        values,
        VOLUME_UNITS,
        collection([feature(p.area, role="area")]),
        None,
        warnings,
        datasets=[v],
    )


VOLUME_UNITS = {"above_m3": "m³", "below_m3": "m³", "net_m3": "m³", "area_m2": "m²", "dz": "m"}


def _volume_warnings(values: dict[str, Any], g: dem.Grid, *sigmas: float | None) -> list[str]:
    out = [
        f"Areas and volumes are in grid units of the engineering CRS at {g.resolution:.3g} m resolution."
    ]
    if g.resampled:
        out.append("The elevation model was reprojected (bilinear) into the engineering CRS.")
    if values["data_coverage"] < 0.999:
        out.append(f"Only {values['data_coverage']:.1%} of the area has data. Gaps are not filled.")
    known = [s for s in sigmas if s]
    if known:
        # Fully correlated height error: the conservative case for a systematic survey offset.
        values["volume_uncertainty_95_m3"] = float(
            1.96 * np.sqrt(sum(s * s for s in known)) * values["area_m2"]
        )
    else:
        out.append("No survey accuracy is recorded, so no volume uncertainty can be given.")
    return out


class PairParams(Params):
    before_id: uuid.UUID
    after_id: uuid.UUID
    area: Geo | None = None
    # Height differences below this are treated as noise and excluded from cut and fill.
    threshold_m: Annotated[float, Field(ge=0, le=100)] = 0.0


def _difference(env: Env, p: PairParams, cap: str) -> tuple[Any, ...]:
    a_ds, a_v = env.dataset(p.before_id, cap)
    b_ds, b_v = env.dataset(p.after_id, cap)
    if a_ds.id == b_ds.id:
        raise ValueError("Choose two different datasets")
    a, b = env.grid(a_ds, a_v), env.grid(b_ds, b_v)
    if b.resolution > a.resolution:
        # Compare on the coarser grid: interpolating detail into it would be fiction.
        a = dem.align_to(a, b)
    else:
        b = dem.align_to(b, a)
    env.progress(0.4, "Comparing elevations")
    dz = b.z - a.z
    if not np.isfinite(dz).any():
        raise ValueError("The two elevation models do not overlap")
    weight = np.ones(dz.shape) if p.area is None else dem.coverage(_polygon(env, p.area)[0], a)
    return a_ds, a_v, b_ds, b_v, a, b, dz, weight


def _diff_output(env: Env, p: PairParams, cap: str) -> Output:
    a_ds, a_v, b_ds, b_v, a, b, dz, weight = _difference(env, p, cap)
    if p.area is None:
        weight = np.isfinite(dz).astype(np.float64)
    used = np.where(np.abs(dz) >= p.threshold_m, dz, np.where(np.isfinite(dz), 0.0, np.nan))
    v = dem.volume_between(used, 0.0, weight, a.cell_area)
    values = {
        "fill_m3": v.pop("above_m3"),
        "cut_m3": v.pop("below_m3"),
        "threshold_m": p.threshold_m,
        **v,
    }
    inside = np.isfinite(dz) & (weight > 0)
    values["changed_area_m2"] = float((weight * (np.abs(used) > 0))[inside].sum() * a.cell_area)
    stats = change.distribution(dz[inside])
    grid = dem.Grid(
        np.where(weight > 0, dz, np.nan), a.transform, a.crs, a.resampled or b.resampled
    )
    dem.write_cog(grid, env.out / "difference.tif")
    limit = float(np.nanpercentile(np.abs(dz[inside]), 98)) or 0.01
    warnings = _volume_warnings(values, grid, env.survey_accuracy(a_ds), env.survey_accuracy(b_ds))
    return Output(
        values | {"distribution": {k: s for k, s in stats.items() if k != "histogram"}},
        {"fill_m3": "m³", "cut_m3": "m³", "net_m3": "m³", "area": "m²", "dz": "m"},
        None if p.area is None else collection([feature(p.area, role="area")]),
        _histogram(stats, "Height change (m)"),
        warnings + env.height_warnings(a_v, b_v),
        {
            "raster": {
                "path": "difference.tif",
                "range": [-limit, limit],
                "bounds": dem.bounds_wgs84(grid),
            }
        },
        [a_v, b_v],
    )


def _histogram(stats: dict[str, Any], label: str) -> dict[str, Any]:
    h = stats["histogram"]
    return {
        "kind": "histogram",
        "x_label": label,
        "y_label": "Count",
        "edges": h["edges"],
        "counts": h["counts"],
    }


@tool(
    "cut_fill",
    "Cut and fill",
    "Earthwork volumes between two elevation models",
    PairParams,
    capability="cut_fill",
)
def cut_fill(env: Env, p: PairParams) -> Output:
    return _diff_output(env, p, "cut_fill")


@tool(
    "dem_diff",
    "DEM difference",
    "Map of height changes between two elevation models",
    PairParams,
    capability="dem_diff",
)
def dem_diff(env: Env, p: PairParams) -> Output:
    return _diff_output(env, p, "dem_diff")


class GridParams(Params):
    dataset_id: uuid.UUID
    cell_m: Positive
    method: Literal["mean", "min", "max"] = "mean"
    # ASPRS classes, e.g. [2] for ground. Empty means all points.
    classes: list[Annotated[int, Field(ge=0, le=255)]] = Field(default_factory=list, max_length=50)
    name: str | None = Field(default=None, max_length=300)


@tool(
    "grid_points",
    "Elevation model from points",
    "Grids a point cloud into a new DEM dataset",
    GridParams,
    capability="gridding",
)
def grid_points(env: Env, p: GridParams) -> Output:
    ds, v = env.dataset(p.dataset_id, "gridding")
    pts = env.points(ds, v, classes=p.classes or None)
    env.progress(0.5, "Gridding")
    g, count = dem.grid_points(pts, env.crs, p.cell_m, p.method)
    filled = float((count > 0).mean())
    new = Dataset(
        project_id=env.project.id,
        survey_id=ds.survey_id,
        name=p.name or f"{ds.name} – DEM {p.cell_m:g} m",
        kind="raster",
        format="geotiff",
        license=ds.license,
        attribution=ds.attribution,
        synthetic=ds.synthetic,
    )
    env.db.add(new)
    env.db.flush()
    raw = version_dir(env.project.id, new.id, 1) / "raw"
    raw.mkdir(parents=True)
    dem.write_cog(g, raw / "dem.tif")
    from ..storage import sha256_file

    env.db.add(
        DatasetVersion(
            dataset_id=new.id,
            number=1,
            filename="dem.tif",
            sha256=sha256_file(raw / "dem.tif"),
            size_bytes=(raw / "dem.tif").stat().st_size,
            provenance=[
                {
                    "step": "derive",
                    "tool": "grid_points",
                    "at": datetime.now(UTC).isoformat(),
                    "from_dataset": str(ds.id),
                    "from_version": v.number,
                    "from_sha256": v.sha256,
                    "parameters": p.model_dump(mode="json"),
                }
            ],
        )
    )
    return Output(
        {
            "dataset_id": str(new.id),
            "cells": int(count.size),
            "filled_ratio": filled,
            "mean_points_per_cell": float(count[count > 0].mean()),
        },
        {},
        None,
        None,
        [] if filled > 0.9 else [f"{1 - filled:.0%} of the cells have no points and stay empty."],
        {"derived_dataset_id": str(new.id)},
        [v],
    )


# --- Clearance -----------------------------------------------------------------------------------


class ClearanceParams(Params):
    dataset_id: uuid.UUID
    line: Geo | None = None
    asset_id: uuid.UUID | None = None
    required_m: Positive
    classes: list[Annotated[int, Field(ge=0, le=255)]] = Field(default_factory=list, max_length=50)


@tool(
    "clearance",
    "Clearance to point cloud",
    "Smallest 3D distance from a line or asset to surveyed points",
    ClearanceParams,
    capability="clearance",
)
def clearance(env: Env, p: ClearanceParams) -> Output:
    if (p.line is None) == (p.asset_id is None):
        raise ValueError("Give either a line or an asset")
    geo = p.line
    if p.asset_id:
        a = env.db.get(Asset, p.asset_id)
        if a is None or a.project_id != env.project.id or a.geom is None:
            raise ValueError("The asset does not exist or has no geometry")
        geo = from_db(a.geom)
    g = parse_geometry(geo, "LineString", "Point")
    axis = env.to_metric(g.coords)
    ds, v = env.dataset(p.dataset_id, "clearance")
    search = p.required_m * 3
    pts = env.points(ds, v, _bbox(axis, search), p.classes or None)
    d = np.concatenate(
        [points_to_polyline(c, axis) for c in np.array_split(pts, len(pts) // 500_000 + 1)]
    )
    i = int(d.argmin())
    bad = d < p.required_m
    worst = pts[bad][np.argsort(d[bad])[:500]]
    warnings = [
        "Points on the object itself count as obstacles. Filter by class if the object was scanned too."
    ]
    if not p.classes:
        warnings.append("All point classes were considered.")
    features = [feature(geo, role="axis")]
    if len(worst):
        features.append(
            feature(
                {"type": "MultiPoint", "coordinates": env.to_llh(worst).tolist()}, role="violation"
            )
        )
    features.append(
        feature(
            {"type": "Point", "coordinates": env.to_llh(pts[i : i + 1])[0].tolist()}, role="closest"
        )
    )
    return Output(
        {
            "minimum_m": float(d[i]),
            "required_m": p.required_m,
            "compliant": bool(not bad.any()),
            "violating_points": int(bad.sum()),
            "points_checked": len(pts),
        },
        {"minimum_m": "m", "required_m": "m"},
        collection(features),
        None,
        warnings,
        datasets=[v],
    )


# --- Registration and change ---------------------------------------------------------------------


class RegisterParams(Params):
    target_id: uuid.UUID
    source_id: uuid.UUID
    max_distance_m: Positive | None = None


@tool(
    "register",
    "Align point clouds",
    "Rigid ICP alignment of one survey to another, with a quality report",
    RegisterParams,
    capability="change",
)
def register_clouds(env: Env, p: RegisterParams) -> Output:
    if p.target_id == p.source_id:
        raise ValueError("Choose two different datasets")
    (t_ds, t_v), (s_ds, s_v) = (
        env.dataset(p.target_id, "change"),
        env.dataset(p.source_id, "change"),
    )
    target, source = env.points(t_ds, t_v), env.points(s_ds, s_v)
    env.progress(0.3, "Aligning")
    r = register(target, source, p.max_distance_m)
    warnings = r.pop("warnings")
    if t_ds.survey_id is None or s_ds.survey_id is None:
        warnings.append("At least one dataset is not linked to a survey date.")
    return Output(
        r,
        {"rmse_m": "m", "translation_m": "m", "rotation_deg": "°"},
        None,
        None,
        warnings + env.height_warnings(t_v, s_v),
        {"applies_to": str(s_ds.id)},
        [t_v, s_v],
    )


class ChangeParams(Params):
    before_id: uuid.UUID
    after_id: uuid.UUID
    threshold_m: Positive | None = None
    method: Literal["plane", "nearest"] = "plane"
    align_first: bool = False
    classes: list[Annotated[int, Field(ge=0, le=255)]] = Field(default_factory=list, max_length=50)


@tool(
    "cloud_change",
    "Point cloud change",
    "Cloud-to-cloud distances with added and removed geometry",
    ChangeParams,
    capability="change",
)
def cloud_change(env: Env, p: ChangeParams) -> Output:
    if p.before_id == p.after_id:
        raise ValueError("Choose two different datasets")
    (a_ds, a_v), (b_ds, b_v) = env.dataset(p.before_id, "change"), env.dataset(p.after_id, "change")
    before, after = (
        env.points(a_ds, a_v, classes=p.classes or None),
        env.points(b_ds, b_v, classes=p.classes or None),
    )
    warnings = env.height_warnings(a_v, b_v)
    for ds, pts in ((a_ds, before), (b_ds, after)):
        if len(pts) > COMPARE_LIMIT:
            warnings.append(
                f"'{ds.name}' was sampled from {len(pts):,} to {COMPARE_LIMIT:,} points."
            )
    before, after = subsample(before, COMPARE_LIMIT), subsample(after, COMPARE_LIMIT)
    env.progress(0.1, "Checking the alignment")
    reg = None
    if p.align_first:
        reg = register(before, after)
        warnings += reg.pop("warnings")
        after = transform.apply(reg["matrix"], after)
    spacing = max(typical_spacing(before), typical_spacing(after))
    rmse = reg["after"]["rmse_m"] if reg else None
    lod = change.detection_limit(
        spacing, env.survey_accuracy(a_ds), env.survey_accuracy(b_ds), rmse
    )
    threshold = p.threshold_m or max(3 * lod, 0.02)
    if threshold < lod:
        warnings.append(f"The threshold is below the estimated detection limit of {lod:.3f} m.")
    if not env.survey_accuracy(a_ds) or not env.survey_accuracy(b_ds):
        warnings.append("Survey accuracy is not recorded, so the detection limit is optimistic.")
    out = change.compare(before, after, threshold, p.method == "plane", env.part(0.2, 0.7))
    s = out["stats"]
    missing = max(s["unrated_ratio_cmp"], s["unrated_ratio_ref"])
    confidence = "high"
    if missing > 0.5 or (reg and reg["confidence"] == "low"):
        confidence = "low"
    elif missing > 0.2 or threshold < lod or (reg and reg["confidence"] == "medium"):
        confidence = "medium"
    gone = out["class_ref"] == change.REMOVED
    pts = np.vstack([after, before[gone]])
    dev = np.concatenate([out["distance_cmp"], out["distance_ref"][gone]]).astype("<f4")
    cls = np.concatenate([out["class_cmp"], out["class_ref"][gone]]).astype("u1")
    bounds = _write_cloud(env, pts, {"Deviation": dev, "ChangeClass": cls}, env.part(0.7, 1.0))
    warnings += out["warnings"]
    warnings.append("Differences describe geometry only. They are not a finding of damage.")
    histogram = _histogram(s["distances"], "Distance (m)")
    s["distances"].pop("histogram")
    return Output(
        s
        | {
            "threshold_m": threshold,
            "detection_limit_m": lod,
            "confidence": confidence,
            "registration": reg,
        },
        {"distances": "m", "threshold_m": "m"},
        None,
        histogram,
        warnings,
        {
            "tileset": {
                "path": "tiles/tileset.json",
                "range": [-3 * threshold, 3 * threshold],
                "bounds": bounds,
                "threshold": threshold,
            }
        },
        [a_v, b_v],
    )


def _write_cloud(
    env: Env, pts: np.ndarray, props: dict[str, np.ndarray], progress: Any
) -> list[float]:
    llh = env.to_llh(pts)
    b = [*llh.min(0).tolist(), *llh.max(0).tolist()]
    frame = enu_frame((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, b[2])
    enu = (geographic_to_ecef(llh) - frame[:3, 3]) @ frame[:3, :3]
    tiles3d.write_pointcloud(reset_dir(env.out / "tiles"), enu, frame, None, props, progress)
    return b


class MeshParams(Params):
    dataset_id: uuid.UUID
    model_id: uuid.UUID
    tolerance_m: Positive = 0.05
    max_distance_m: Positive = 1.0
    sample: Annotated[int, Field(ge=1000, le=200_000)] = 50_000


@tool(
    "cloud_to_mesh",
    "Cloud to model",
    "Signed distances from surveyed points to a model surface",
    MeshParams,
    capability="change",
)
def cloud_to_mesh(env: Env, p: MeshParams) -> Output:
    ds, v = env.dataset(p.dataset_id, "change")
    m_ds, m_v = env.dataset(p.model_id, "cloud_to_mesh")
    data = np.load(env.norm(m_ds, m_v) / "mesh.npz")
    assert m_v.crs_wkt
    place = Placement(m_v.crs_wkt, m_v.transform, m_v.vertical_offset_m)
    origin = np.array(m_v.meta["origin"])
    verts = env.to_metric(place(data["vertices"] + origin))
    box = env.to_metric(place(corners(m_v.meta["bounds"])))
    pts = env.points(ds, v, _bbox(box, p.max_distance_m))
    in_reach = len(pts)
    pts = subsample(pts, p.sample)
    d = change.cloud_to_mesh(verts, data["faces"], pts, env.part(0.1, 0.8))
    near = np.abs(d) <= p.max_distance_m
    if not near.any():
        raise ValueError("No points lie within the maximum distance of the model")
    stats = change.distribution(d[near])
    bounds = _write_cloud(env, pts[near], {"Deviation": d[near].astype("<f4")}, env.part(0.8, 1.0))
    histogram = _histogram(stats, "Distance to model (m)")
    stats.pop("histogram")
    return Output(
        stats
        | {
            "within_tolerance_ratio": float((np.abs(d[near]) <= p.tolerance_m).mean()),
            "tolerance_m": p.tolerance_m,
            "points_measured": len(pts),
            "points_ignored_as_too_far": int((~near).sum()),
        },
        {"distances": "m"},
        None,
        histogram,
        [
            *env.height_warnings(v, m_v),
            f"{len(pts):,} of {in_reach:,} points near the model were measured.",
            "The sign follows the model's face orientation and is unreliable if faces are inconsistent.",
        ],
        {
            "tileset": {
                "path": "tiles/tileset.json",
                "range": [-3 * p.tolerance_m, 3 * p.tolerance_m],
                "bounds": bounds,
                "threshold": p.tolerance_m,
            }
        },
        [v, m_v],
    )


def dump(out: Output) -> dict[str, Any]:
    """JSON-safe payload; fails loudly if a tool produced NaN."""
    payload = {
        "values": out.values,
        "units": out.units,
        "overlay": out.overlay,
        "series": out.series,
        "warnings": out.warnings,
        "artifacts": out.artifacts,
        "table": out.table,
    }
    return json.loads(json.dumps(payload, allow_nan=False, default=str))
