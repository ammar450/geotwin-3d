"""GLB writer producing per-component feature IDs, so clients can pick and style components.

Uses EXT_mesh_features and EXT_structural_metadata. Input is Z-up; glTF is Y-up.
"""

import json
from typing import Any

import numpy as np

MAX_EXACT_FLOAT_ID = 2**24


def write_feature_glb(
    vertices: np.ndarray,
    faces: np.ndarray,
    face_feature: np.ndarray,
    face_color: np.ndarray,
    ids: list[str],
    names: list[str],
) -> bytes:
    if len(ids) >= MAX_EXACT_FLOAT_ID:
        raise ValueError("Too many components for a single model")
    tri = np.asarray(vertices, dtype=np.float64)[faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(normal, axis=1, keepdims=True)
    keep = length[:, 0] > 1e-12
    tri, face_feature, face_color = tri[keep], face_feature[keep], face_color[keep]
    normal = normal[keep] / length[keep]
    if len(tri) == 0:
        raise ValueError("The model has no non-degenerate triangles")
    pos = tri.reshape(-1, 3).astype("<f4")
    nrm = np.repeat(normal, 3, axis=0).astype("<f4")
    col = np.repeat(face_color, 3, axis=0).astype("u1")
    fid = np.repeat(face_feature, 3).astype("<f4")

    views: list[dict[str, Any]] = []
    blob = bytearray()

    def view(data: bytes, target: int | None = None) -> int:
        blob.extend(b"\0" * (-len(blob) % 8))
        v: dict[str, Any] = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
        if target:
            v["target"] = target
        views.append(v)
        blob.extend(data)
        return len(views) - 1

    count = len(pos)
    accessors: list[dict[str, Any]] = [
        {
            "bufferView": view(pos.tobytes(), 34962),
            "componentType": 5126,
            "count": count,
            "type": "VEC3",
            "min": pos.min(0).tolist(),
            "max": pos.max(0).tolist(),
        },
        {
            "bufferView": view(nrm.tobytes(), 34962),
            "componentType": 5126,
            "count": count,
            "type": "VEC3",
        },
        {
            "bufferView": view(col.tobytes(), 34962),
            "componentType": 5121,
            "normalized": True,
            "count": count,
            "type": "VEC4",
        },
        {
            "bufferView": view(fid.tobytes(), 34962),
            "componentType": 5126,
            "count": count,
            "type": "SCALAR",
        },
    ]

    def strings(values: list[str]) -> dict[str, Any]:
        enc = [v.encode() for v in values]
        offsets = np.concatenate([[0], np.cumsum([len(e) for e in enc])]).astype("<u4")
        # A bufferView may not be empty.
        return {
            "values": view(b"".join(enc) or b"\0"),
            "stringOffsets": view(offsets.tobytes()),
            "stringOffsetType": "UINT32",
        }

    table = {
        "class": "component",
        "count": len(ids),
        "properties": {"id": strings(ids), "name": strings(names)},
    }
    has_alpha = bool((col[:, 3] < 255).any())
    gltf = {
        "asset": {"version": "2.0", "generator": "GeoTwin 3D"},
        "extensionsUsed": ["EXT_mesh_features", "EXT_structural_metadata"],
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "matrix": [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]}],
        "materials": [
            {
                "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 0.9},
                "doubleSided": True,
                "alphaMode": "BLEND" if has_alpha else "OPAQUE",
            }
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": 0,
                            "NORMAL": 1,
                            "COLOR_0": 2,
                            "_FEATURE_ID_0": 3,
                        },
                        "material": 0,
                        "mode": 4,
                        "extensions": {
                            "EXT_mesh_features": {
                                "featureIds": [
                                    {"featureCount": len(ids), "attribute": 0, "propertyTable": 0}
                                ]
                            }
                        },
                    }
                ]
            }
        ],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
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
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    blob.extend(b"\0" * (-len(blob) % 4))
    total = 12 + 8 + len(js) + 8 + len(blob)
    return b"".join(
        [
            b"glTF",
            np.array([2, total, len(js)], dtype="<u4").tobytes(),
            b"JSON",
            js,
            np.array([len(blob)], dtype="<u4").tobytes(),
            b"BIN\0",
            bytes(blob),
        ]
    )
