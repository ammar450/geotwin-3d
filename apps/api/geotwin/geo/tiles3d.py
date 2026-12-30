"""3D Tiles writer: additive octree for point clouds, single-tile wrapper for models.

A dedicated writer is used (instead of py3dtiles) because per-point classification, intensity and
deviation must reach the client for styling, and because jobs need progress and cancellation.
Points stay on disk (memmap); the index costs about 12 bytes of RAM per point.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

MAX_POINTS_PER_TILE = 40_000
GRID = 48
MAX_DEPTH = 20
Progress = Callable[[float, str], None]


def _pad(b: bytes, n: int, fill: bytes) -> bytes:
    return b + fill * (-len(b) % n)


def pnts(xyz: np.ndarray, rgb: np.ndarray | None, props: dict[str, np.ndarray]) -> bytes:
    """Encode one Point Cloud tile. `xyz` is float64 in the tileset's local frame."""
    center = (xyz.min(0) + xyz.max(0)) / 2
    body = (xyz - center).astype("<f4").tobytes()
    ft: dict[str, Any] = {
        "POINTS_LENGTH": len(xyz),
        "RTC_CENTER": center.tolist(),
        "POSITION": {"byteOffset": 0},
    }
    if rgb is not None:
        ft["RGB"] = {"byteOffset": len(body)}
        body += rgb.astype("u1").tobytes()
    body = _pad(body, 8, b"\0")
    kinds = {"f": ("<f4", "FLOAT"), "H": ("<u2", "UNSIGNED_SHORT"), "B": ("u1", "UNSIGNED_BYTE")}
    bt: dict[str, Any] = {}
    bt_body = b""
    # Widest types first keeps every array aligned to its own component size.
    for name, arr in sorted(props.items(), key=lambda kv: -kv[1].dtype.itemsize):
        dtype, label = kinds[arr.dtype.char]
        bt[name] = {"byteOffset": len(bt_body), "componentType": label, "type": "SCALAR"}
        bt_body += _pad(arr.astype(dtype).tobytes(), 4, b"\0")
    bt_body = _pad(bt_body, 8, b"\0")
    # The header is 28 bytes, so the JSON must end at 4 (mod 8) for the body to be 8-aligned.
    fj = json.dumps(ft).encode()
    fj += b" " * ((-(len(fj) + 28)) % 8)
    bj = b""
    if bt:
        bj = json.dumps(bt).encode()
        bj += b" " * (-len(bj) % 8)
    total = 28 + len(fj) + len(body) + len(bj) + len(bt_body)
    header = (
        b"pnts"
        + np.array([1, total, len(fj), len(body), len(bj), len(bt_body)], dtype="<u4").tobytes()
    )
    return header + fj + body + bj + bt_body


def _box(lo: np.ndarray, hi: np.ndarray) -> dict[str, Any]:
    c, h = (lo + hi) / 2, np.maximum((hi - lo) / 2, 1e-3)
    return {"box": [*c.tolist(), h[0], 0, 0, 0, h[1], 0, 0, 0, h[2]]}


def _column_major(m: np.ndarray) -> list[float]:
    return np.asarray(m, dtype=np.float64).T.ravel().tolist()


def write_pointcloud(
    out: Path,
    xyz: np.ndarray,
    root_transform: np.ndarray,
    rgb: np.ndarray | None = None,
    props: dict[str, np.ndarray] | None = None,
    progress: Progress = lambda p, m: None,
) -> dict[str, Any]:
    """Every input point lands in exactly one tile (refine=ADD), so nothing is lost or repeated."""
    props = props or {}
    n = len(xyz)
    if n == 0:
        raise ValueError("The point cloud is empty")
    out.mkdir(parents=True, exist_ok=True)
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for i in range(0, n, 2_000_000):
        lo = np.minimum(lo, xyz[i : i + 2_000_000].min(0))
        hi = np.maximum(hi, xyz[i : i + 2_000_000].max(0))
    size = float(max((hi - lo).max(), 1e-3))
    order = np.random.default_rng(0).permutation(n).astype(np.uint32)
    written = tiles = 0

    def emit(name: str, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        nonlocal written, tiles
        idx = np.sort(idx)  # sequential reads from the memmap
        pts = np.asarray(xyz[idx])
        data = pnts(
            pts,
            None if rgb is None else np.asarray(rgb[idx]),
            {k: np.asarray(v[idx]) for k, v in props.items()},
        )
        (out / f"{name}.pnts").write_bytes(data)
        written += len(idx)
        tiles += 1
        progress(written / n, f"Tiled {written:,} of {n:,} points")
        return pts.min(0), pts.max(0)

    def build(name: str, idx: np.ndarray, origin: np.ndarray, edge: float, depth: int) -> dict:
        if len(idx) <= MAX_POINTS_PER_TILE or depth >= MAX_DEPTH:
            # At the depth limit duplicates can exceed a tile; split them over sibling tiles.
            parts = [
                idx[i : i + MAX_POINTS_PER_TILE] for i in range(0, len(idx), MAX_POINTS_PER_TILE)
            ]
            nodes = []
            for k, part in enumerate(parts):
                tile = name if k == 0 else f"{name}_{k}"
                a, b = emit(tile, part)
                nodes.append(
                    {
                        "boundingVolume": _box(a, b),
                        "geometricError": 0.0,
                        "refine": "ADD",
                        "content": {"uri": f"{tile}.pnts"},
                    }
                )
            if len(nodes) == 1:
                return nodes[0]
            first = nodes[0]
            first["boundingVolume"] = _box(origin, origin + edge)
            first["children"] = nodes[1:]
            return first
        # One point per grid cell gives an even sample regardless of scan density. `idx` is in
        # random order, so capping the selection does not favour any region.
        pts = np.asarray(xyz[idx])
        cell = np.clip(((pts - origin) / edge * GRID).astype(np.int64), 0, GRID - 1)
        _, first_in_cell = np.unique(
            cell[:, 0] * GRID * GRID + cell[:, 1] * GRID + cell[:, 2], return_index=True
        )
        if len(first_in_cell) > MAX_POINTS_PER_TILE:
            first_in_cell = np.sort(first_in_cell)[:MAX_POINTS_PER_TILE]
        chosen = np.zeros(len(idx), dtype=bool)
        chosen[first_in_cell] = True
        half = edge / 2
        octant = ((pts >= origin + half) * np.array([1, 2, 4])).sum(1).astype(np.uint8)
        del pts, cell
        node: dict[str, Any] = {
            "geometricError": edge / GRID,
            "refine": "ADD",
            "content": {"uri": f"{name}.pnts"},
            "children": [],
        }
        emit(name, idx[chosen])
        box_lo, box_hi = np.maximum(origin, lo), np.minimum(origin + edge, hi)
        node["boundingVolume"] = _box(box_lo, np.maximum(box_hi, box_lo))
        groups = [idx[(octant == o) & ~chosen] for o in range(8)]
        del idx, chosen, octant
        for o in range(8):
            if len(groups[o]):
                shift = np.array([o & 1, (o >> 1) & 1, (o >> 2) & 1]) * half
                node["children"].append(
                    build(f"{name}{o}", groups[o], origin + shift, half, depth + 1)
                )
        return node

    root = build("r", order, lo, size * (1 + 1e-9), 0)
    root["transform"] = _column_major(root_transform)
    (out / "tileset.json").write_text(
        json.dumps({"asset": {"version": "1.0"}, "geometricError": size, "root": root})
    )
    return {"points": n, "tiles": tiles}


def write_model_tileset(
    out: Path, glb: bytes, lo: np.ndarray, hi: np.ndarray, root_transform: np.ndarray
) -> None:
    """Wrap one GLB as a 3D Tiles 1.1 tileset. Bounds are in the Z-up local frame."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "model.glb").write_bytes(glb)
    diag = float(np.linalg.norm(hi - lo))
    scale = float(np.cbrt(abs(np.linalg.det(np.asarray(root_transform)[:3, :3]))))
    (out / "tileset.json").write_text(
        json.dumps(
            {
                "asset": {"version": "1.1"},
                "geometricError": max(diag * scale, 1.0) * 4,
                "root": {
                    "transform": _column_major(root_transform),
                    "boundingVolume": _box(lo, hi),
                    "geometricError": 0.0,
                    "refine": "REPLACE",
                    "content": {"uri": "model.glb"},
                },
            }
        )
    )
