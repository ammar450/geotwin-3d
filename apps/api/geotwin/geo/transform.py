"""Rigid/similarity transforms: control-point solving with quality metrics."""

from typing import Any

import numpy as np


def apply(m: Any, xyz: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float64)
    return np.asarray(xyz, dtype=np.float64) @ m[:3, :3].T + m[:3, 3]


def validate(m: Any) -> np.ndarray:
    a = np.asarray(m, dtype=np.float64)
    if a.shape != (4, 4) or not np.isfinite(a).all():
        raise ValueError("Transform must be a finite 4x4 matrix")
    if not np.allclose(a[3], [0, 0, 0, 1]):
        raise ValueError("The last row of the transform must be 0 0 0 1")
    if np.linalg.det(a[:3, :3]) < 1e-12:
        raise ValueError("Transform is singular or mirrors the geometry")
    return a


def compose(
    translation: list[float], rotation_deg: list[float], scale: float, pivot: list[float]
) -> np.ndarray:
    """Scale, then rotate about X, Y, Z (extrinsic, degrees) around a pivot, then translate."""
    if scale <= 0:
        raise ValueError("Scale must be positive")
    rx, ry, rz = np.radians(rotation_deg)
    cx, sx, cy, sy, cz, sz = np.cos(rx), np.sin(rx), np.cos(ry), np.sin(ry), np.cos(rz), np.sin(rz)
    r = (
        np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
        @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    )
    p = np.asarray(pivot, dtype=np.float64)
    m = np.eye(4)
    m[:3, :3] = scale * r
    m[:3, 3] = p + np.asarray(translation, dtype=np.float64) - m[:3, :3] @ p
    return m


def _umeyama(src: np.ndarray, dst: np.ndarray, with_scale: bool) -> np.ndarray:
    mu_s, mu_d = src.mean(0), dst.mean(0)
    s, d = src - mu_s, dst - mu_d
    u, sing, vt = np.linalg.svd(d.T @ s / len(src))
    sign = np.ones(3)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[2] = -1
    r = u @ np.diag(sign) @ vt
    scale = float((sing * sign).sum() / (s**2).sum(1).mean()) if with_scale else 1.0
    m = np.eye(4)
    m[:3, :3] = scale * r
    m[:3, 3] = mu_d - scale * r @ mu_s
    return m


def solve_control_points(src: Any, dst: Any, with_scale: bool = True) -> dict[str, Any]:
    """Least-squares similarity transform (Umeyama 1991) with residuals.

    Leave-one-out errors are reported beside the fit residuals: with few points the fit residuals
    alone look much better than the transform really is.
    """
    a, b = np.asarray(src, dtype=np.float64), np.asarray(dst, dtype=np.float64)
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 3 or len(a) < 3:
        raise ValueError("At least three control points with X, Y and Z are required")
    spread = np.linalg.svd(a - a.mean(0), compute_uv=False)
    if spread[0] == 0 or spread[1] / spread[0] < 1e-3:
        raise ValueError("Control points are collinear, so the rotation is undetermined")
    m = _umeyama(a, b, with_scale)
    res = apply(m, a) - b
    norms = np.linalg.norm(res, axis=1)
    loo: list[float] | None = None
    if len(a) >= 4:
        loo = []
        for i in range(len(a)):
            keep = np.arange(len(a)) != i
            sub = np.linalg.svd(a[keep] - a[keep].mean(0), compute_uv=False)
            if sub[1] / sub[0] < 1e-3:
                loo = None
                break
            mi = _umeyama(a[keep], b[keep], with_scale)
            loo.append(float(np.linalg.norm(apply(mi, a[i : i + 1]) - b[i])))
    warnings = []
    if len(a) == 3:
        warnings.append("Only three points: there is no redundancy to reveal a blunder.")
    return {
        "matrix": m.tolist(),
        "scale": float(np.cbrt(np.linalg.det(m[:3, :3]))),
        "rmse_m": float(np.sqrt((norms**2).mean())),
        "rmse_xy_m": float(np.sqrt((res[:, :2] ** 2).sum(1).mean())),
        "rmse_z_m": float(np.sqrt((res[:, 2] ** 2).mean())),
        "max_m": float(norms.max()),
        "residuals_m": norms.tolist(),
        "leave_one_out_m": loo,
        "warnings": warnings,
    }
