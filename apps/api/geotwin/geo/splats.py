"""Gaussian splats: SPZ coding and a 3D Tiles hierarchy that CesiumJS renders natively.

Cesium accepts splats in tilesets only as glTF with KHR_gaussian_splatting and SPZ compression.
SPZ quantises: positions to 24-bit fixed point, colour, opacity, scale and rotation to 8 bits.
Splats are therefore for looking at. The uploaded file stays the reference.
"""

import gzip
import json
import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .tiles3d import _box, _column_major

MAGIC = 0x5053474E
SH_COEFFICIENTS = (0, 3, 8, 15)
COLOR_SCALE = 0.15
MAX_PER_TILE = 60_000
MAX_DEPTH = 12
Y_UP_TO_Z_UP = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1.0]])
EXTENSIONS = ["KHR_gaussian_splatting", "KHR_gaussian_splatting_compression_spz_2"]


@dataclass
class Splats:
    """`scale` is logarithmic, `alpha` 0..1, `rotation` x, y, z, w, `sh` (n, coefficients, rgb)."""

    xyz: np.ndarray
    color: np.ndarray
    alpha: np.ndarray
    scale: np.ndarray
    rotation: np.ndarray
    sh: np.ndarray

    def __len__(self) -> int:
        return len(self.xyz)

    def take(self, i: np.ndarray) -> "Splats":
        return Splats(*(getattr(self, k)[i] for k in FIELDS))

    @property
    def degree(self) -> int:
        return SH_COEFFICIENTS.index(self.sh.shape[1])


FIELDS = ("xyz", "color", "alpha", "scale", "rotation", "sh")


def _byte(a: np.ndarray) -> np.ndarray:
    return np.rint(a).clip(0, 255).astype("u1")


def encode_spz(s: Splats) -> bytes:
    """SPZ version 3. Version 2 loses too much precision in the rotation."""
    reach = float(np.abs(s.xyz).max()) if len(s) else 0.0
    bits = max(0, min(12, math.floor(math.log2((2**23 - 1) / max(reach, 1e-6)))))
    fixed = np.rint(np.asarray(s.xyz, "f8") * (1 << bits)).astype("<i4")
    q = s.rotation / np.maximum(np.linalg.norm(s.rotation, axis=1, keepdims=True), 1e-12)
    header = np.array([MAGIC, 3, len(s)], "<u4").tobytes() + bytes([s.degree, bits, 0, 0])
    body = b"".join(
        [
            fixed.view("u1").reshape(-1, 3, 4)[:, :, :3].tobytes(),
            _byte(s.alpha * 255).tobytes(),
            _byte(s.color * (COLOR_SCALE * 255) + 127.5).tobytes(),
            _byte((s.scale + 10) * 16).tobytes(),
            _pack_rotation(q).tobytes(),
            _byte(s.sh * 128 + 128).tobytes(),
        ]
    )
    return gzip.compress(header + body, 6, mtime=0)


def decode_spz(data: bytes, max_splats: int) -> Splats:
    """SPZ versions 2 and 3. The declared count limits how much is ever unpacked."""
    z = zlib.decompressobj(31)
    try:
        head = z.decompress(data, 16)
        if len(head) < 16:
            raise ValueError("The SPZ file is damaged")
        magic, version, n = np.frombuffer(head, "<u4", 3).tolist()
        degree, bits = head[12], head[13]
        if magic != MAGIC or version not in (2, 3) or degree > 3 or bits > 23:
            raise ValueError(
                "Only SPZ versions 2 and 3 with up to 3 harmonic degrees are supported"
            )
        if not 0 < n <= max_splats:
            raise ValueError(f"The SPZ file has {n:,} splats; the limit is {max_splats:,}")
        k = SH_COEFFICIENTS[degree]
        rot = 3 if version == 2 else 4
        sizes = [9 * n, n, 3 * n, 3 * n, rot * n, 3 * k * n]
        body = z.decompress(z.unconsumed_tail, sum(sizes))
    except zlib.error as e:
        raise ValueError("The SPZ file is damaged") from e
    if len(body) < sum(sizes):
        raise ValueError("The SPZ file is incomplete")
    ends = np.cumsum([0, *sizes])
    pos, alpha, color, scale, rotation, sh = (
        np.frombuffer(body, "u1", sizes[i], int(ends[i])) for i in range(6)
    )
    p = pos.reshape(-1, 3, 3).astype("i4")
    xyz = p[:, :, 0] | p[:, :, 1] << 8 | p[:, :, 2] << 16
    xyz = np.where(xyz & 0x800000, xyz - 0x1000000, xyz) / (1 << bits)
    if version == 2:
        q3 = rotation.reshape(-1, 3) / 127.5 - 1
        q = np.column_stack([q3, np.sqrt(np.maximum(0, 1 - (q3**2).sum(1)))])
    else:
        q = _smallest_three(np.frombuffer(rotation.tobytes(), "<u4"))
    return Splats(
        xyz,
        (color.reshape(-1, 3) / 255 - 0.5) / COLOR_SCALE,
        alpha / 255,
        scale.reshape(-1, 3) / 16 - 10,
        q,
        (sh.reshape(n, k, 3) - 128.0) / 128,
    )


def _pack_rotation(q: np.ndarray) -> np.ndarray:
    """The three smaller components as sign and 9 bits. The largest follows from unit length."""
    largest = np.abs(q).argmax(1)
    q = q * np.where(q[np.arange(len(q)), largest] < 0, -1, 1)[:, None]
    out = largest.astype("<u4")
    for i in range(4):
        size = np.rint(np.abs(q[:, i]) / math.sqrt(0.5) * 511).clip(0, 511).astype("<u4")
        out = np.where(largest == i, out, out << 10 | (q[:, i] < 0).astype("<u4") << 9 | size)
    return out.astype("<u4")


def _smallest_three(v: np.ndarray) -> np.ndarray:
    largest = (v >> 30).astype(int)
    q = np.zeros((len(v), 4))
    rest, total = v.copy(), np.zeros(len(v))
    for i in (3, 2, 1, 0):
        here = largest != i
        part = (rest & 511) / 511 * math.sqrt(0.5) * np.where(rest >> 9 & 1, -1, 1)
        q[here, i] = part[here]
        total[here] += part[here] ** 2
        rest = np.where(here, rest >> 10, rest)
    q[np.arange(len(v)), largest] = np.sqrt(np.maximum(0, 1 - total))
    return q


def splat_glb(s: Splats) -> bytes:
    spz = encode_spz(s)
    n = len(s)
    lo, hi = s.xyz.min(0).tolist(), s.xyz.max(0).tolist()
    p = "KHR_gaussian_splatting:"
    names = [("POSITION", 5126, "VEC3"), ("COLOR_0", 5121, "VEC4")]
    names += [(p + "SCALE", 5126, "VEC3"), (p + "ROTATION", 5126, "VEC4")]
    for degree in range(1, s.degree + 1):
        for c in range(2 * degree + 1):
            names.append((f"{p}SH_DEGREE_{degree}_COEF_{c}", 5126, "VEC3"))
    accessors: list[dict[str, Any]] = []
    for name, component, kind in names:
        a: dict[str, Any] = {"componentType": component, "count": n, "type": kind}
        if name == "COLOR_0":
            a["normalized"] = True
        if name == "POSITION":
            a |= {"min": lo, "max": hi}
        accessors.append(a)
    primitive = {
        "attributes": {name: i for i, (name, _, _) in enumerate(names)},
        "mode": 0,
        "extensions": {
            EXTENSIONS[0]: {
                "kernel": "ellipse",
                "colorSpace": "srgb_rec709_display",
                "sortingMethod": "cameraDistance",
                "projection": "perspective",
                "extensions": {EXTENSIONS[1]: {"bufferView": 0}},
            }
        },
    }
    gltf = {
        "asset": {"version": "2.0", "generator": "GeoTwin 3D"},
        "extensionsUsed": EXTENSIONS,
        "extensionsRequired": EXTENSIONS,
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": accessors,
        "bufferViews": [{"buffer": 0, "byteLength": len(spz)}],
        "buffers": [{"byteLength": len(spz)}],
    }
    return pack_glb(gltf, spz)


def pack_glb(gltf: dict[str, Any], blob: bytes) -> bytes:
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    blob += b"\0" * (-len(blob) % 4)
    return b"".join(
        [
            b"glTF",
            np.array([2, 28 + len(js) + len(blob), len(js)], "<u4").tobytes(),
            b"JSON",
            js,
            np.array([len(blob)], "<u4").tobytes(),
            b"BIN\0",
            blob,
        ]
    )


def write_splats(
    out: Path,
    s: Splats,
    transform: np.ndarray,
    progress: Callable[[float, str], None] = lambda p, m: None,
) -> dict[str, Any]:
    """Octree with additive refinement: large opaque splats first, every splat in one tile.

    The data stay in their own axes, because turning splats would also mean turning their
    spherical harmonics. The root transform undoes the glTF axis convention instead.
    """
    out.mkdir(parents=True, exist_ok=True)
    top2 = np.sort(s.scale, axis=1)[:, 1:].sum(1)
    order = np.argsort(-(np.log(np.maximum(s.alpha, 1e-3)) + top2))
    tiles = done = 0
    rot = Y_UP_TO_Z_UP[:3, :3]

    def node(idx: np.ndarray, lo: np.ndarray, size: float, depth: int) -> dict[str, Any]:
        nonlocal tiles, done
        here = idx if depth >= MAX_DEPTH else idx[:MAX_PER_TILE]
        rest = idx[len(here) :]
        part = s.take(here)
        name = f"{tiles}.glb"
        tiles += 1
        (out / name).write_bytes(splat_glb(part))
        done += len(here)
        progress(done / len(s), f"Writing splat tiles ({done:,} of {len(s):,})")
        children = []
        if len(rest):
            half = size / 2
            octant = ((s.xyz[rest] >= lo + half) @ np.array([1, 2, 4])).astype(int)
            for o in range(8):
                sub = rest[octant == o]
                if len(sub):
                    corner = lo + half * np.array([o & 1, o >> 1 & 1, o >> 2 & 1])
                    children.append(node(sub, corner, half, depth + 1))
        # Splats reach beyond their centres, so bounds include three standard deviations.
        reach = np.exp(np.minimum(part.scale.max(1), 5))[:, None] * 3
        box = [(part.xyz - reach).min(0), (part.xyz + reach).max(0)]
        for c in children:
            b = np.array(c["boundingVolume"]["box"])
            mid, h = b[:3] @ rot, np.abs(np.array([b[3], b[7], b[11]]) @ rot)
            box = [np.minimum(box[0], mid - h), np.maximum(box[1], mid + h)]
        ends = np.array(box) @ rot.T
        t: dict[str, Any] = {
            "boundingVolume": _box(ends.min(0), ends.max(0)),
            "geometricError": size / 64 if children else 0.0,
            "refine": "ADD",
            "content": {"uri": name},
        }
        if children:
            t["children"] = children
        return t

    lo = s.xyz.min(0)
    size = float(max(np.ptp(s.xyz, axis=0).max(), 1e-3))
    root = node(order, lo, size, 0)
    m = np.asarray(transform) @ np.linalg.inv(Y_UP_TO_Z_UP)
    root["transform"] = _column_major(m)
    tileset = {
        "asset": {"version": "1.1"},
        "extensionsUsed": ["3DTILES_content_gltf"],
        "extensions": {
            "3DTILES_content_gltf": {
                "extensionsUsed": EXTENSIONS,
                "extensionsRequired": EXTENSIONS,
            }
        },
        "geometricError": size,
        "root": root,
    }
    (out / "tileset.json").write_text(json.dumps(tileset))
    return {"tiles": tiles, "splats": done}
