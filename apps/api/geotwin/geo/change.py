"""Point cloud change detection. Reports geometry only: a difference is not a damage finding."""

from collections.abc import Callable
from typing import Any

import numpy as np
from scipy.ndimage import binary_dilation
from scipy.spatial import cKDTree

from .registration import typical_spacing

UNCHANGED, ADDED, REMOVED, NO_REFERENCE = 0, 1, 2, 3
CHUNK = 200_000


def nearest(
    ref: np.ndarray, pts: np.ndarray, plane: bool, tick: Callable[[float], None]
) -> tuple[np.ndarray, np.ndarray]:
    """Distance of `pts` to `ref`: (nearest-point distance, signed plane distance or same)."""
    tree = cKDTree(ref)
    d_near, d_plane = np.empty(len(pts)), np.empty(len(pts))
    k = min(8, len(ref)) if plane else 1
    for a in range(0, len(pts), CHUNK):
        q = pts[a : a + CHUNK]
        d, i = tree.query(q, k=k, workers=2)
        d, i = d.reshape(len(q), k), i.reshape(len(q), k)
        d_near[a : a + CHUNK] = d[:, 0]
        if plane and k >= 3:
            nb = ref[i]
            c = nb.mean(1)
            rel = nb - c[:, None]
            val, vec = np.linalg.eigh(np.einsum("nki,nkj->nij", rel, rel))
            n = vec[:, :, 0]
            n = np.where(n[:, 2:3] < 0, -n, n)  # positive means upwards
            signed = np.einsum("ni,ni->n", q - c, n)
            # The plane is an extrapolation away from its neighbourhood, or where the
            # neighbours are not planar. The point distance is the honest fallback there.
            radius = np.sqrt((rel**2).sum(2).max(1))
            lateral = np.sqrt(np.maximum(((q - c) ** 2).sum(1) - signed**2, 0))
            flat = val[:, 0] <= 0.05 * np.maximum(val[:, 1], 1e-18)
            use = flat & (lateral <= 1.5 * radius)
            sign = np.where(signed < 0, -1.0, 1.0)
            d_plane[a : a + CHUNK] = np.where(use, signed, sign * d[:, 0])
        else:
            d_plane[a : a + CHUNK] = d[:, 0]
        tick(min(1.0, (a + CHUNK) / len(pts)))
    return d_near, d_plane


class Coverage:
    """Plan-view occupancy, used to tell 'nothing there before' from 'never surveyed'."""

    def __init__(self, xyz: np.ndarray, cell: float) -> None:
        extent = xyz[:, :2].max(0) - xyz[:, :2].min(0)
        self.cell = max(cell, float(extent.max()) / 4000)
        self.lo = xyz[:, :2].min(0) - 2 * self.cell
        shape = np.ceil((extent + 4 * self.cell) / self.cell).astype(int) + 1
        self.mask = np.zeros(shape, dtype=bool)
        i = ((xyz[:, :2] - self.lo) / self.cell).astype(int)
        self.mask[i[:, 0], i[:, 1]] = True
        self.mask = binary_dilation(self.mask)

    def __call__(self, xyz: np.ndarray) -> np.ndarray:
        i = np.floor((xyz[:, :2] - self.lo) / self.cell).astype(int)
        ok = ((i >= 0) & (i < self.mask.shape)).all(1)
        out = np.zeros(len(xyz), dtype=bool)
        out[ok] = self.mask[i[ok, 0], i[ok, 1]]
        return out


def distribution(d: np.ndarray, bins: int = 60) -> dict[str, Any]:
    if len(d) == 0:
        return {"count": 0}
    lo, hi = np.percentile(d, [0.5, 99.5])
    if hi - lo < 1e-9:
        lo, hi = lo - 1e-3, hi + 1e-3
    counts, edges = np.histogram(d, bins=bins, range=(lo, hi))
    return {
        "count": len(d),
        "mean_m": float(d.mean()),
        "std_m": float(d.std()),
        "median_m": float(np.median(d)),
        "rms_m": float(np.sqrt((d**2).mean())),
        "p05_m": float(np.percentile(d, 5)),
        "p95_m": float(np.percentile(d, 95)),
        "max_abs_m": float(np.abs(d).max()),
        "histogram": {"counts": counts.tolist(), "edges": edges.tolist()},
    }


def detection_limit(spacing: float, *sigmas: float | None) -> float:
    """95 % level of detection from the known error sources plus sampling (spacing / 4)."""
    known = [s for s in sigmas if s]
    return float(1.96 * np.sqrt(sum(s * s for s in known) + (spacing / 4) ** 2))


def compare(
    ref: np.ndarray,
    cmp: np.ndarray,
    threshold: float,
    plane: bool = True,
    progress: Callable[[float, str], None] = lambda p, m: None,
) -> dict[str, Any]:
    """Classify points of both epochs. Distances of `cmp` are signed when `plane` is on."""
    if threshold <= 0:
        raise ValueError("The change threshold must be positive")
    origin = ref.mean(0)
    ref, cmp = ref - origin, cmp - origin
    s_ref, s_cmp = typical_spacing(ref), typical_spacing(cmp)
    _, dist_c = nearest(ref, cmp, plane, lambda f: progress(0.45 * f, "Measuring new epoch"))
    _, dist_r = nearest(cmp, ref, plane, lambda f: progress(0.45 + 0.45 * f, "Measuring old epoch"))
    cell = max(5 * max(s_ref, s_cmp), threshold)
    seen_by_ref, seen_by_cmp = Coverage(ref, cell)(cmp), Coverage(cmp, cell)(ref)

    class_c = np.where(np.abs(dist_c) > threshold, ADDED, UNCHANGED).astype(np.uint8)
    class_r = np.where(np.abs(dist_r) > threshold, REMOVED, UNCHANGED).astype(np.uint8)
    class_c[~seen_by_ref] = NO_REFERENCE
    class_r[~seen_by_cmp] = NO_REFERENCE
    warnings = []
    ratio = max(s_ref, s_cmp) / max(min(s_ref, s_cmp), 1e-9)
    if ratio > 2:
        warnings.append(f"Sampling density differs {ratio:.1f}x between the surveys.")
    if threshold < max(s_ref, s_cmp) and not plane:
        warnings.append("The threshold is below the point spacing; expect false changes.")
    missing = float((class_c == NO_REFERENCE).mean())
    if missing > 0.05:
        warnings.append(
            f"{missing:.0%} of the new points lie outside the old survey and are not rated."
        )
    rated = class_c != NO_REFERENCE
    return {
        "distance_cmp": dist_c,
        "class_cmp": class_c,
        "distance_ref": dist_r,
        "class_ref": class_r,
        "stats": {
            "distances": distribution(dist_c[rated]),
            "spacing_ref_m": s_ref,
            "spacing_cmp_m": s_cmp,
            "points_ref": len(ref),
            "points_cmp": len(cmp),
            "added_points": int((class_c == ADDED).sum()),
            "removed_points": int((class_r == REMOVED).sum()),
            "changed_ratio": float((class_c[rated] == ADDED).mean()) if rated.any() else 0.0,
            "unrated_ratio_cmp": missing,
            "unrated_ratio_ref": float((class_r == NO_REFERENCE).mean()),
        },
        "warnings": warnings,
    }


def cloud_to_mesh(
    vertices: np.ndarray,
    faces: np.ndarray,
    pts: np.ndarray,
    progress: Callable[[float, str], None] = lambda p, m: None,
) -> np.ndarray:
    """Signed distance to the closest triangle; positive on the side its normal faces."""
    import trimesh

    origin = vertices.mean(0)
    mesh = trimesh.Trimesh(vertices - origin, faces, process=False)
    out = np.empty(len(pts))
    step = 5_000
    for a in range(0, len(pts), step):
        q = pts[a : a + step] - origin
        close, d, tri = trimesh.proximity.closest_point(mesh, q)
        side = np.einsum("ij,ij->i", q - close, mesh.face_normals[tri])
        out[a : a + step] = np.where(side < 0, -d, d)
        progress(min(1.0, (a + step) / len(pts)), "Measuring distances to the model")
    return out
