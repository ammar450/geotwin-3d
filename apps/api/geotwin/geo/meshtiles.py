"""Streamable 3D Tiles for large models.

Textured meshes become a hierarchy with real levels of detail. Leaves hold the original triangles,
UVs, normals and textures. Every level above joins its children and simplifies the result, with
smaller textures. Texture images are shared between tiles, so UVs never have to be repacked.
Models of separate parts are only grouped by location: every part keeps its exact shape.
"""

import io
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .glb import write_feature_glb
from .splats import pack_glb
from .tiles3d import _box

LEAF = 50_000
MAX_TEXTURE = 8192
MIN_TEXTURE = 256
# Cesium lays about one image tile over each model tile, so smaller tiles give sharper photos.
PART_TILE_M = 250.0
Progress = Callable[[float, str], None]


@dataclass
class Textured:
    """Unique vertices with everything a vertex carries. Z-up metres."""

    v: np.ndarray
    f: np.ndarray
    uv: np.ndarray
    n: np.ndarray
    material: np.ndarray  # per vertex
    feature: np.ndarray  # per vertex

    def part(self, faces: np.ndarray) -> "Textured":
        used, inv = np.unique(faces, return_inverse=True)
        return Textured(
            self.v[used],
            inv.reshape(-1, 3),
            self.uv[used],
            self.n[used],
            self.material[used],
            self.feature[used],
        )


@dataclass
class Material:
    """`image` holds the original encoded file. `color` is a 0..1 RGBA factor."""

    image: bytes | None = None
    mime: str = "image/jpeg"
    color: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0, 1.0])
    unlit: bool = True
    size: tuple[int, int] = (1, 1)


def weld(parts: list[Textured]) -> Textured:
    at = np.cumsum([0, *(len(p.v) for p in parts)])
    m = Textured(
        np.vstack([p.v for p in parts]),
        np.vstack([p.f + at[i] for i, p in enumerate(parts)]),
        *(
            np.concatenate([getattr(p, k) for p in parts])
            for k in ("uv", "n", "material", "feature")
        ),
    )
    # Bytes, not rounding: copies of one vertex are identical because borders never move.
    key = np.hstack(
        [m.v.astype("<f4"), m.uv.astype("<f4"), m.material[:, None], m.feature[:, None]]
    ).astype("<f8")
    rows = np.ascontiguousarray(key).view([("", "V56")]).ravel()
    _, first, inverse = np.unique(rows, return_index=True, return_inverse=True)
    f = inverse.ravel()[m.f]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    return Textured(m.v[first], f, m.uv[first], m.n[first], m.material[first], m.feature[first])


def simplify(m: Textured, target: int) -> tuple[Textured, float]:
    """Quadric simplification that keeps texture seams, and the deviation it caused in metres."""
    import fast_simplification as fs

    if len(m.f) <= target:
        return m, 0.0
    centre = m.v.mean(0)
    pts = np.ascontiguousarray(m.v - centre, "f8")
    tri = np.ascontiguousarray(m.f, "i4")
    share = 1 - target / len(m.f)
    *_, faces, collapses = fs.simplify(pts, tri, share, return_collapses=True, preserve_border=True)
    if len(faces) > 2 * target:
        # Photo textures are cut into many small patches. Far away, hairline gaps between them
        # are smaller than a pixel, but keeping every patch border would leave the tile heavy.
        *_, collapses = fs.simplify(pts, tri, share, return_collapses=True)
    v, f, mapping = fs.replay_simplification(pts, tri, collapses)
    mapping = np.asarray(mapping).ravel()
    old = np.flatnonzero((mapping >= 0) & (mapping < len(v)))
    new = mapping[old]
    # Vertices are only joined within one texture patch, so averaging their UVs is meaningful.
    gap = pts[old] - v[new]
    w = 1 / ((gap**2).sum(1) + 1e-10)
    total = np.maximum(np.bincount(new, w, len(v)), 1e-30)

    def mean(a: np.ndarray) -> np.ndarray:
        return (
            np.column_stack([np.bincount(new, w * a[old, i], len(v)) for i in range(a.shape[1])])
            / total[:, None]
        )

    normal = mean(m.n)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-9)
    owner = np.zeros(len(v), dtype=int)
    # Closest last, so that it wins. Vertices that did not move keep their exact position.
    order = np.argsort(-(gap**2).sum(1), kind="stable")
    owner[new[order]] = old[order]
    off = np.abs((gap * m.n[old]).sum(1))
    error = float(np.quantile(off, 0.99)) if len(off) else 0.0
    same = np.linalg.norm(pts[owner] - v, axis=1) < 1e-7
    v = np.where(same[:, None], m.v[owner], v + centre)
    out = Textured(
        v, np.asarray(f, dtype=np.int64), mean(m.uv), normal, m.material[owner], m.feature[owner]
    )
    return out, error


class TextureSet:
    """Writes each texture in halving sizes, on demand."""

    def __init__(self, out: Path, materials: list[Material]) -> None:
        from PIL import Image

        self.out, self.materials = out, materials
        self.made: dict[tuple[int, int], tuple[str, str]] = {}
        out.mkdir(parents=True, exist_ok=True)
        for m in materials:
            if m.image is not None:
                with Image.open(io.BytesIO(m.image)) as im:
                    m.size, m.mime = im.size, f"image/{(im.format or 'jpeg').lower()}"

    def get(self, i: int, level: int) -> tuple[str, str] | None:
        from PIL import Image

        m = self.materials[i]
        if m.image is None:
            return None
        size = max(m.size)
        while level and size >> level < MIN_TEXTURE:
            level -= 1
        while size >> level > MAX_TEXTURE:
            level += 1
        if (i, level) not in self.made:
            keep = level == 0 and m.mime in ("image/jpeg", "image/png")
            alpha = m.mime != "image/jpeg"
            kind = m.mime if keep else ("image/png" if alpha else "image/jpeg")
            name = f"{i}_{level}.{'jpg' if kind == 'image/jpeg' else 'png'}"
            if keep:
                (self.out / name).write_bytes(m.image)
            else:
                with Image.open(io.BytesIO(m.image)) as im:
                    small = im.convert("RGBA" if alpha else "RGB").resize(
                        (max(1, m.size[0] >> level), max(1, m.size[1] >> level)),
                        Image.Resampling.LANCZOS,
                    )
                    small.save(self.out / name, quality=90)  # PNG ignores the quality
            self.made[i, level] = (name, kind)
        return self.made[i, level]

    def texel(self, m: Textured, level: int) -> float:
        """Typical ground size of a texel in metres, over the triangles of `m`."""
        t, uv = m.v[m.f], m.uv[m.f]
        area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
        d1, d2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        px = np.array([w * h for w, h in (x.size for x in self.materials)], float)
        texels = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) * px[m.material[m.f[:, 0]]]
        ok = texels > 0
        if not ok.any():
            return 0.0
        return float(np.sqrt(area[ok].sum() / texels[ok].sum())) * 2**level


def textured_glb(
    m: Textured,
    materials: list[Material],
    textures: TextureSet,
    level: int,
    names: list[tuple[str, str]],
) -> bytes:
    """One tile. Images are referenced, not embedded."""
    blob = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def view(a: np.ndarray, target: int | None = None) -> int:
        blob.extend(b"\0" * (-len(blob) % 8))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": a.nbytes})
        if target:
            views[-1]["target"] = target
        blob.extend(a.tobytes())
        return len(views) - 1

    def accessor(
        a: np.ndarray, component: int, kind: str, target: int = 34962, **extra: Any
    ) -> int:
        accessors.append(
            {
                "bufferView": view(a, target),
                "componentType": component,
                "count": len(a),
                "type": kind,
                **extra,
            }
        )
        return len(accessors) - 1

    def y_up(a: np.ndarray) -> np.ndarray:
        return np.column_stack([a[:, 0], a[:, 2], -a[:, 1]]).astype("<f4")

    primitives: list[dict[str, Any]] = []
    mats: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    present, local = np.unique(m.feature, return_inverse=True)
    m = Textured(m.v, m.f, m.uv, m.n, m.material, local.ravel())
    face_material = m.material[m.f[:, 0]]
    for k in np.unique(face_material).tolist():
        p = m.part(m.f[face_material == k])
        pos = y_up(p.v)
        attributes = {
            "POSITION": accessor(
                pos, 5126, "VEC3", min=pos.min(0).tolist(), max=pos.max(0).tolist()
            ),
            "NORMAL": accessor(y_up(p.n), 5126, "VEC3"),
            "_FEATURE_ID_0": accessor(p.feature.astype("<f4"), 5126, "SCALAR"),
        }
        look = materials[k]
        pbr: dict[str, Any] = {
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
            "baseColorFactor": look.color,
        }
        image = textures.get(k, level)
        if image:
            attributes["TEXCOORD_0"] = accessor(p.uv.astype("<f4"), 5126, "VEC2")
            pbr["baseColorTexture"] = {"index": len(images)}
            images.append({"uri": f"../textures/{image[0]}", "mimeType": image[1]})
        mat: dict[str, Any] = {"pbrMetallicRoughness": pbr, "doubleSided": True}
        if look.unlit:
            mat["extensions"] = {"KHR_materials_unlit": {}}
        if image and image[1] == "image/png":
            mat |= {"alphaMode": "MASK", "alphaCutoff": 0.5}
        primitives.append(
            {
                "attributes": attributes,
                "indices": accessor(p.f.ravel().astype("<u4"), 5125, "SCALAR", 34963),
                "material": len(mats),
                "extensions": {
                    "EXT_mesh_features": {
                        "featureIds": [
                            {"featureCount": len(present), "attribute": 0, "propertyTable": 0}
                        ]
                    }
                },
            }
        )
        mats.append(mat)

    def strings(values: list[str]) -> dict[str, int]:
        raw = [x.encode() for x in values]
        ends = np.cumsum([0, *map(len, raw)]).astype("<u4")
        return {
            "values": view(np.frombuffer(b"".join(raw) or b" ", "u1")),
            "stringOffsets": view(ends),
        }

    chosen = [names[i] for i in present.tolist()]
    table = {
        "class": "component",
        "count": len(chosen),
        "properties": {
            "id": strings([c[0] for c in chosen]),
            "name": strings([c[1] for c in chosen]),
        },
    }
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "GeoTwin 3D"},
        "extensionsUsed": ["EXT_mesh_features", "EXT_structural_metadata", "KHR_materials_unlit"],
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": primitives}],
        "materials": mats,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob) + -len(blob) % 4}],
        "extensions": {
            "EXT_structural_metadata": {
                "schema": {
                    "id": "geotwin",
                    "classes": {
                        "component": {
                            "properties": {"id": {"type": "STRING"}, "name": {"type": "STRING"}}
                        }
                    },
                },
                "propertyTables": [table],
            }
        },
    }
    if images:
        # Trilinear filtering with mipmaps keeps distant photo textures from flickering.
        gltf |= {
            "images": images,
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
            "textures": [{"source": i, "sampler": 0} for i in range(len(images))],
        }
    return pack_glb(gltf, bytes(blob))


def _halves(centres: np.ndarray, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    c = centres[idx]
    axis = int(np.ptp(c, axis=0).argmax())
    order = idx[np.argsort(c[:, axis], kind="stable")]
    return order[: len(order) // 2], order[len(order) // 2 :]


def build_textured(
    out: Path,
    m: Textured,
    materials: list[Material],
    names: list[tuple[str, str]],
    progress: Progress = lambda p, t: None,
) -> dict[str, Any]:
    """Writes tiles and textures below `out` and returns the tree without a placement."""
    (out / "lod").mkdir(parents=True, exist_ok=True)
    textures = TextureSet(out / "textures", materials)
    centres = m.v[m.f].mean(1)
    total = max(len(m.f), 1)
    count = done = 0

    def node(idx: np.ndarray) -> tuple[dict[str, Any], Textured, int]:
        nonlocal count, done
        children: list[dict[str, Any]] = []
        level, error = 0, 0.0
        if len(idx) <= LEAF:
            mesh = m.part(m.f[idx])
            done += len(idx)
            progress(done / total, f"Building levels of detail ({done:,} of {total:,} triangles)")
        else:
            made = [node(h) for h in _halves(centres, idx)]
            children = [c for c, _, _ in made]
            level = max(lv for _, _, lv in made) + 1
            mesh, moved = simplify(weld([p for _, p, _ in made]), LEAF)
            below = max(float(c["geometricError"]) for c in children)
            error = max(below * 1.01, below + moved, textures.texel(mesh, level))
        name = f"lod/{count}.glb"
        count += 1
        (out / name).write_bytes(textured_glb(mesh, materials, textures, level, names))
        lo, hi = mesh.v.min(0), mesh.v.max(0)
        for c in children:
            b = np.array(c["boundingVolume"]["box"])
            h = b[[3, 7, 11]]
            lo, hi = np.minimum(lo, b[:3] - h), np.maximum(hi, b[:3] + h)
        t: dict[str, Any] = {
            "boundingVolume": _box(lo, hi),
            "geometricError": error,
            "refine": "REPLACE",
            "content": {"uri": f"../{name}"},
        }
        if children:
            t["children"] = children
        return t, mesh, level

    root, top, levels = node(np.arange(len(m.f)))
    return {
        "root": root,
        "tiles": count,
        "levels": levels + 1,
        "coarsest_triangles": len(top.f),
        "texel_m": textures.texel(m, 0),
    }


def build_parts(
    out: Path,
    v: np.ndarray,
    f: np.ndarray,
    feature: np.ndarray,
    color: np.ndarray,
    names: list[tuple[str, str]],
) -> dict[str, Any]:
    """Groups separate parts by location. No simplification, so there is nothing to refine."""
    (out / "lod").mkdir(parents=True, exist_ok=True)
    tri = v[f]
    size = np.bincount(feature, minlength=len(names))
    centre = (
        np.column_stack([np.bincount(feature, tri[:, :, k].mean(1), len(names)) for k in range(3)])
        / np.maximum(size, 1)[:, None]
    )
    count = 0

    def node(parts: np.ndarray) -> dict[str, Any]:
        nonlocal count
        inside = np.isin(feature, parts)
        lo, hi = tri[inside].min((0, 1)), tri[inside].max((0, 1))
        t: dict[str, Any] = {"boundingVolume": _box(lo, hi), "refine": "ADD"}
        wide = float((hi - lo)[:2].max()) > PART_TILE_M and inside.sum() > 1000
        if len(parts) == 1 or (inside.sum() <= LEAF and not wide):
            local = np.zeros(len(names), dtype=int)
            local[parts] = np.arange(len(parts))
            name = f"lod/{count}.glb"
            count += 1
            data = write_feature_glb(
                v,
                f[inside],
                local[feature[inside]],
                color[inside],
                [names[i][0] for i in parts],
                [names[i][1] for i in parts],
            )
            (out / name).write_bytes(data)
            # Small enough to be skipped when it covers less than a few pixels.
            return t | {"geometricError": 0.0, "content": {"uri": f"../{name}"}}
        return t | {
            "geometricError": float(np.linalg.norm(hi - lo)),
            "children": [node(h) for h in _halves(centre, parts)],
        }

    root = node(np.flatnonzero(size))
    return {"root": root, "tiles": count, "levels": 1}


def write_tileset(out: Path, tree: dict[str, Any], transform: np.ndarray) -> None:
    root = dict(tree["root"], transform=np.asarray(transform, "f8").T.ravel().tolist())
    size = float(np.linalg.norm(np.array(root["boundingVolume"]["box"])[[3, 7, 11]])) * 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "tileset.json").write_text(
        json.dumps(
            {
                "asset": {"version": "1.1"},
                "geometricError": max(size, root["geometricError"], 1.0) * 4,
                "root": root,
            }
        )
    )
