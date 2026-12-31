"""Quantized-mesh terrain tiles (the format of CesiumTerrainProvider) from a height grid."""

import numpy as np

from .crs import geographic_to_ecef

POSTS = 65
LEVEL_ZERO = 180.0  # degrees per tile of the geographic TMS grid
RADII = np.array([6378137.0, 6378137.0, 6356752.314245179])


def _grid_indices(n: int) -> np.ndarray:
    a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    # Row 0 is the southern edge. Counter-clockwise seen from above.
    return np.column_stack([a, a + 1, a + n, a + 1, a + n + 1, a + n]).ravel()


def _by_first_use(idx: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The format needs vertices in the order in which triangles first use them."""
    _, first = np.unique(idx, return_index=True)
    order = np.argsort(first)  # new position -> grid position
    place = np.empty_like(order)
    place[order] = np.arange(len(order))
    return place[idx], order, place


INDICES, ORDER, PLACE = _by_first_use(_grid_indices(POSTS))


def _zigzag(v: np.ndarray) -> bytes:
    d = np.diff(v.astype("i4"), prepend=0)
    return ((d << 1) ^ (d >> 31)).astype("<u2").tobytes()


def _watermark(idx: np.ndarray) -> bytes:
    highest = np.maximum.accumulate(np.concatenate([[-1], idx[:-1]])) + 1
    return (highest - idx).astype("<u2").tobytes()


def _oct(n: np.ndarray) -> bytes:
    p = n[:, :2] / np.abs(n).sum(1, keepdims=True)
    sign = np.where(p >= 0, 1.0, -1.0)
    p = np.where(n[:, 2:] < 0, (1 - np.abs(p[:, ::-1])) * sign, p)
    return np.rint((p.clip(-1, 1) + 1) * 127.5).astype("u1").tobytes()


def encode(padded: np.ndarray, west: float, south: float, size: float) -> bytes:
    """`padded` holds POSTS + 2 rows from south to north, one post beyond every edge.

    The extra ring gives neighbouring tiles identical normals along their common edge.
    """
    n, step = POSTS, size / (POSTS - 1)
    k = np.arange(-1, n + 1)
    lon, lat = np.meshgrid(west + k * step, np.clip(south + k * step, -90, 90))
    ecef = geographic_to_ecef(np.column_stack([lon.ravel(), lat.ravel(), padded.ravel()]))
    g = ecef.reshape(n + 2, n + 2, 3)
    normal = np.cross(g[1:-1, 2:] - g[1:-1, :-2], g[2:, 1:-1] - g[:-2, 1:-1]).reshape(-1, 3)
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    p = g[1:-1, 1:-1].reshape(-1, 3)
    up = p / np.linalg.norm(p, axis=1, keepdims=True)
    normal = np.where(length > 1e-9, normal / np.maximum(length, 1e-9), up)

    h = padded[1:-1, 1:-1].ravel()
    lo, hi = float(h.min()), float(h.max())
    centre = (p.min(0) + p.max(0)) / 2
    radius = float(np.linalg.norm(p - centre, axis=1).max())
    # Horizon culling point, computed in ellipsoid-scaled space.
    s = p / RADII
    way = centre / RADII
    way /= np.linalg.norm(way)
    m = np.maximum((s**2).sum(1), 1.0)
    d = np.sqrt(m)
    cos_a = (s / d[:, None]) @ way
    sin_a = np.linalg.norm(np.cross(s / d[:, None], way), axis=1)
    cos_b, sin_b = 1 / d, np.sqrt(m - 1) / d
    away = cos_a * cos_b - sin_a * sin_b
    # Tiles of the lowest levels reach around the globe and are never hidden.
    far = way * float((1 / away).max()) if (away > 1e-3).all() else way * 1e6

    axis = np.rint(np.linspace(0, 32767, n)).astype("i4")
    u, v = np.tile(axis, n), np.repeat(axis, n)
    q = np.rint((h - lo) / max(hi - lo, 1e-9) * 32767).astype("i4")
    grid = PLACE.reshape(n, n)
    edges = [grid[:, 0], grid[0], grid[:, -1], grid[-1]]  # west, south, east, north
    u, v, q = u[ORDER], v[ORDER], q[ORDER]
    oct_normals = _oct(normal[ORDER])
    return b"".join(
        [
            centre.astype("<f8").tobytes(),
            np.array([lo, hi], "<f4").tobytes(),
            np.array([*centre, radius, *far], "<f8").tobytes(),
            np.array([n * n], "<u4").tobytes(),
            _zigzag(u),
            _zigzag(v),
            _zigzag(q),
            np.array([len(INDICES) // 3], "<u4").tobytes(),
            _watermark(INDICES),
            *(np.array([len(e)], "<u4").tobytes() + e.astype("<u2").tobytes() for e in edges),
            bytes([1]),
            np.array([len(oct_normals)], "<u4").tobytes(),
            oct_normals,
        ]
    )


def finest_level(resolution_m: float) -> int:
    """The level whose post spacing first reaches the resolution of the source."""
    spacing = LEVEL_ZERO / (POSTS - 1) * 111_320
    return int(np.clip(np.ceil(np.log2(spacing / max(resolution_m, 1e-3)) - 0.25), 0, 21))


def available(bounds: list[float], finest: int) -> list[list[dict[str, int]]]:
    """Tiles that differ from the flat surroundings. The rest is interpolated by the client."""
    out = [[{"startX": 0, "startY": 0, "endX": 1, "endY": 0}]]
    for z in range(1, finest + 1):
        size = LEVEL_ZERO / 2**z
        x0, x1 = (
            int(np.clip((b + 180) // size, 0, 2 ** (z + 1) - 1)) for b in (bounds[0], bounds[3])
        )
        y0, y1 = (int(np.clip((b + 90) // size, 0, 2**z - 1)) for b in (bounds[1], bounds[4]))
        out.append([{"startX": x0, "startY": y0, "endX": x1, "endY": y1}])
    return out
