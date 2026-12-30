"""Coarse-to-fine rigid registration (small_gicp) with an independent quality report."""

from typing import Any

import numpy as np
import small_gicp
from scipy.spatial import cKDTree

from .transform import apply


def typical_spacing(xyz: np.ndarray, sample: int = 5000) -> float:
    """Median nearest-neighbour distance within the cloud."""
    if len(xyz) < 2:
        raise ValueError("At least two points are required")
    pick = np.random.default_rng(0).choice(len(xyz), min(sample, len(xyz)), replace=False)
    d, _ = cKDTree(xyz).query(xyz[pick], k=2)
    return float(np.median(d[:, 1]))


def subsample(xyz: np.ndarray, limit: int) -> np.ndarray:
    if len(xyz) <= limit:
        return np.asarray(xyz, dtype=np.float64)
    pick = np.sort(np.random.default_rng(0).choice(len(xyz), limit, replace=False))
    return np.asarray(xyz[pick], dtype=np.float64)


def residual_report(
    target: np.ndarray, source: np.ndarray, max_distance: float, spacing: float
) -> dict[str, Any]:
    """Point-to-plane residuals over the overlap. Independent of the optimiser's own error."""
    tree = cKDTree(target)
    pts = subsample(source, 50_000)
    k = min(8, len(target))
    d, i = tree.query(pts, k=k, workers=2)
    d, i = d.reshape(len(pts), k), i.reshape(len(pts), k)
    inlier = d[:, 0] <= max_distance
    overlap = float(inlier.mean())
    if inlier.sum() < 50:
        return {"overlap_ratio": overlap, "rmse_m": None, "median_m": None, "p95_m": None}
    nb = target[i[inlier]]
    c = nb.mean(1)
    cov = np.einsum("nki,nkj->nij", nb - c[:, None], nb - c[:, None])
    normal = np.linalg.eigh(cov)[1][:, :, 0]
    r = np.abs(np.einsum("ni,ni->n", pts[inlier] - c, normal))
    return {
        "overlap_ratio": overlap,
        "rmse_m": float(np.sqrt((r**2).mean())),
        "median_m": float(np.median(r)),
        "p95_m": float(np.percentile(r, 95)),
        "point_spacing_m": spacing,
    }


def register(
    target: np.ndarray, source: np.ndarray, max_distance: float | None = None
) -> dict[str, Any]:
    """Find the rigid transform moving `source` onto `target` (both in the same metric frame)."""
    target, source = subsample(target, 1_000_000), subsample(source, 1_000_000)
    origin = target.mean(0)
    t, s = target - origin, source - origin
    spacing = max(typical_spacing(t), typical_spacing(s), 1e-4)
    extent = float(np.linalg.norm(t.max(0) - t.min(0)))
    start = max_distance or max(extent * 0.05, spacing * 10)
    before = residual_report(t, s, start, spacing)
    m = np.eye(4)
    iterations, converged = 0, False
    for factor, reach in ((8.0, start), (4.0, start / 2), (2.0, max(start / 6, spacing * 4))):
        res = small_gicp.align(
            t,
            s,
            init_T_target_source=m,
            registration_type="GICP",
            downsampling_resolution=spacing * factor,
            max_correspondence_distance=reach,
            num_threads=2,
            max_iterations=60,
            rotation_epsilon=1e-6,
            translation_epsilon=spacing * 1e-4,
        )
        if res.num_inliers < 20:
            continue
        m = np.asarray(res.T_target_source, dtype=np.float64)
        iterations += int(res.iterations)
        converged = bool(res.converged)
    after = residual_report(t, apply(m, s), max(start / 6, spacing * 4), spacing)

    # Express the matrix in absolute coordinates.
    world = m.copy()
    world[:3, 3] = m[:3, 3] + origin - m[:3, :3] @ origin
    angle = np.degrees(np.arccos(np.clip((np.trace(m[:3, :3]) - 1) / 2, -1, 1)))
    shift = apply(world, source.mean(0, keepdims=True))[0] - source.mean(0)
    warnings = []
    if not converged:
        warnings.append("The optimiser did not converge.")
    if after["overlap_ratio"] < 0.5:
        warnings.append("Less than half of the points overlap, so the alignment is weak.")
    if after["rmse_m"] is not None and after["rmse_m"] > 3 * spacing:
        warnings.append("Residuals exceed three times the point spacing.")
    warnings.append(
        "Registration assumes most of the scene is unchanged; uniform real movement is absorbed."
    )
    confidence = "high"
    if after["rmse_m"] is None or not converged or after["overlap_ratio"] < 0.3:
        confidence = "low"
    elif after["overlap_ratio"] < 0.6 or after["rmse_m"] > 2 * spacing:
        confidence = "medium"
    return {
        "matrix": world.tolist(),
        "converged": converged,
        "iterations": iterations,
        "rotation_deg": float(angle),
        "translation_m": shift.tolist(),
        "before": before,
        "after": after,
        "confidence": confidence,
        "warnings": warnings,
    }
