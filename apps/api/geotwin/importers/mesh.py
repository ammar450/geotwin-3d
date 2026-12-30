"""Triangle models: glTF/GLB, OBJ, PLY meshes, IFC and CityGML.

All are normalised to mesh.npz (Z-up metres around `origin`) and components.json.
"""

import json
import re
from pathlib import Path
from typing import Any, cast

import numpy as np

from ..geo.glb import write_feature_glb
from ..storage import extract_zip
from .base import Ctx, ImportFailed, Outcome, register

CAPS = ["mesh", "components", "cloud_to_mesh"]
Y_TO_Z = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype=np.float64)


class Collector:
    """Accumulates components, each a set of triangles with metadata."""

    def __init__(self) -> None:
        self.v: list[np.ndarray] = []
        self.f: list[np.ndarray] = []
        self.face_feature: list[np.ndarray] = []
        self.color: list[np.ndarray] = []
        self.components: list[dict[str, Any]] = []
        self.n = 0

    def add(
        self,
        cid: str,
        name: str,
        ctype: str,
        v: np.ndarray,
        f: np.ndarray,
        color: np.ndarray,
        props: dict[str, Any] | None = None,
    ) -> None:
        if len(f) == 0 or not np.isfinite(v).all():
            return
        k = len(self.components)
        self.v.append(np.asarray(v, dtype=np.float64))
        self.f.append(np.asarray(f, dtype=np.int64) + self.n)
        self.n += len(v)
        self.face_feature.append(np.full(len(f), k))
        c = np.asarray(color, dtype="u1").reshape(-1, 4)
        self.color.append(np.repeat(c, len(f), axis=0) if len(c) == 1 else c)
        self.components.append(
            {
                "id": cid[:200],
                "name": name[:300],
                "type": ctype,
                "props": props or {},
                "bounds": [*v.min(0).tolist(), *v.max(0).tolist()],
            }
        )

    def write(self, ctx: Ctx, extra: dict[str, Any], glb: bytes | None = None) -> dict[str, Any]:
        if not self.components:
            raise ImportFailed("The model contains no triangles")
        ids = [c["id"] for c in self.components]
        if len(set(ids)) != len(ids):
            seen: dict[str, int] = {}
            for c in self.components:
                seen[c["id"]] = k = seen.get(c["id"], 0) + 1
                if k > 1:
                    c["id"] = f"{c['id']}#{k}"
        v = np.vstack(self.v)
        lo, hi = v.min(0), v.max(0)
        # GPUs use 32-bit floats: keep projected coordinates out of the vertex buffer.
        origin = (
            np.zeros(3) if np.abs(np.vstack([lo, hi])).max() < 5000 else np.floor((lo + hi) / 2)
        )
        if glb is not None:
            origin = np.zeros(3)
        faces, feature = np.vstack(self.f), np.concatenate(self.face_feature)
        color = np.vstack(self.color)
        np.savez(ctx.norm / "mesh.npz", vertices=v - origin, faces=faces, feature=feature)
        (ctx.norm / "components.json").write_text(json.dumps(self.components), encoding="utf-8")
        if glb is None:
            glb = write_feature_glb(
                v - origin,
                faces,
                feature,
                color,
                [c["id"] for c in self.components],
                [c["name"] for c in self.components],
            )
        ctx.render.mkdir(parents=True, exist_ok=True)
        (ctx.render / "model.glb").write_bytes(glb)
        return {
            "triangles": len(faces),
            "vertices": len(v),
            "components": len(self.components),
            "origin": origin.tolist(),
            "bounds": [*lo.tolist(), *hi.tolist()],
            "pickable_components": extra.pop("pickable", True),
            **extra,
        }


def _main_file(ctx: Ctx, suffixes: tuple[str, ...]) -> Path:
    """The file itself, or the matching file of an uploaded ZIP bundle."""
    with ctx.src.open("rb") as f:
        if f.read(2) != b"PK":
            return ctx.src
    files = extract_zip(ctx.src, ctx.norm / "bundle")
    found = sorted((p for p in files if p.suffix.lower() in suffixes), key=lambda p: len(p.parts))
    if not found:
        raise ImportFailed(f"The archive contains no {' or '.join(suffixes)} file")
    return found[0]


def _unit(options: dict[str, Any]) -> float:
    u = float(options.get("unit_to_m", 1.0))
    if not 1e-6 < u < 1e6:
        raise ImportFailed("The unit factor is out of range")
    return u


class _Resolver:
    """Resolve texture/buffer references inside the bundle only: no URLs, no traversal."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def get(self, name: str) -> bytes:
        from ..storage import resolve_inside

        if re.match(r"^[a-zA-Z][\w+.-]*:", name):
            raise ImportFailed("The model refers to external URLs")
        p = resolve_inside(self.base, name.strip())
        if not p.is_file():
            raise ImportFailed(
                f"The model refers to '{name}', which is missing. Upload a ZIP bundle."
            )
        return p.read_bytes()

    def namespaced(self, namespace: str) -> "_Resolver":
        return self

    def keys(self) -> list[str]:
        return []

    def __getitem__(self, name: str) -> bytes:
        return self.get(name)


def _generic(ctx: Ctx, suffix: str, y_up_default: bool) -> Outcome:
    import trimesh

    path = _main_file(ctx, (f".{suffix}",))
    y_up = ctx.options.get("up_axis", "y" if y_up_default else "z") == "y"
    notes = []
    try:
        with path.open("rb") as f:
            loaded = (
                trimesh.load(
                    f,
                    file_type=suffix,
                    process=False,
                    resolver=cast(Any, _Resolver(path.parent)),
                    split_object=True,
                )
                if suffix == "obj"
                else trimesh.load(
                    f, file_type=suffix, process=False, resolver=cast(Any, _Resolver(path.parent))
                )
            )
    except ImportFailed:
        raise
    except Exception as e:
        raise ImportFailed(f"The {suffix.upper()} model could not be read: {e}") from e
    scene = loaded if isinstance(loaded, trimesh.Scene) else trimesh.Scene(loaded)
    unit = _unit(ctx.options)
    col = Collector()
    textured = False
    for node in scene.graph.nodes_geometry:
        m, geom_name = scene.graph[node]
        g = scene.geometry[geom_name]
        if not isinstance(g, trimesh.Trimesh) or not len(g.faces):
            continue
        v = trimesh.transform_points(g.vertices, m) * unit
        if y_up:
            v = v @ Y_TO_Z.T
        material = getattr(g.visual, "material", None)
        textured |= (
            getattr(material, "baseColorTexture", None) is not None
            or getattr(material, "image", None) is not None
        )
        try:
            color = cast(Any, g.visual).to_color().face_colors
            if len(color) != len(g.faces):
                raise ValueError
        except Exception:
            color = np.array([[190, 195, 200, 255]])
        col.add(str(node), str(node), "mesh", v, g.faces, color)
    ctx.progress(0.7, "Preparing the model")
    glb = None
    if textured and unit == 1.0:
        # Keep original materials. Trade-off: components are listed but not pickable in 3D.
        if suffix == "glb" and y_up:
            glb = path.read_bytes()
        else:
            if not y_up:
                r = np.eye(4)
                r[:3, :3] = Y_TO_Z.T
                scene.apply_transform(r)
            glb = scene.export(file_type="glb")
        notes.append("Textures are kept, so single components cannot be picked in the 3D view.")
    elif textured:
        notes.append("Textures were dropped because the model had to be rescaled to metres.")
    meta = col.write(ctx, {"up_axis": "y" if y_up else "z", "pickable": glb is None}, glb)
    return Outcome(meta, None, None, CAPS, notes)


@register("glb", "Binary glTF", "mesh", (".glb",))
def glb(ctx: Ctx) -> Outcome:
    return _generic(ctx, "glb", True)


@register("gltf", "glTF", "mesh", (".gltf", ".zip"), "Zip the .gltf with its buffers and textures")
def gltf(ctx: Ctx) -> Outcome:
    return _generic(ctx, "gltf", True)


@register(
    "obj", "Wavefront OBJ", "mesh", (".obj", ".zip"), "Zip the .obj with its .mtl and textures"
)
def obj(ctx: Ctx) -> Outcome:
    return _generic(ctx, "obj", False)


@register("ply_mesh", "PLY mesh", "mesh", (".ply",))
def ply_mesh(ctx: Ctx) -> Outcome:
    return _generic(ctx, "ply", False)


# --- IFC -----------------------------------------------------------------------------------------


def _ifc_georeference(model: Any) -> tuple[str | None, list[list[float]] | None, list[str]]:
    import ifcopenshell.util.unit

    if model.schema.upper().startswith("IFC2X3"):
        return None, None, []
    conversions = model.by_type("IfcMapConversion")
    if not conversions:
        return None, None, []
    c = conversions[0]
    unit = ifcopenshell.util.unit.calculate_unit_scale(model)
    # Eastings, Northings and height are in the CRS's MapUnit, or else in the project unit.
    map_unit, notes = unit, []
    named = getattr(c.TargetCRS, "MapUnit", None)
    if named is not None:
        map_unit = _length_unit(named)
    elif unit != 1.0:
        notes.append(
            "The map conversion names no map unit, so the project unit applies to its coordinates, "
            "as the IFC standard says. Check the position."
        )
    ax, ay = c.XAxisAbscissa, c.XAxisOrdinate
    angle = np.arctan2(ay, ax) if ax is not None and ay is not None else 0.0
    # Geometry arrives in metres. Scale converts file units to map units, and the result is
    # needed in metres again.
    k = (c.Scale or 1.0) * map_unit / unit
    m = np.eye(4)
    m[:2, :2] = k * np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    m[2, 2] = k
    m[:3, 3] = np.array([c.Eastings, c.Northings, c.OrthogonalHeight]) * map_unit
    name = getattr(c.TargetCRS, "Name", None) or ""
    code = re.search(r"EPSG\W*(\d{4,6})", name, re.IGNORECASE)
    if not code:
        return None, m.tolist(), [*notes, f"The map conversion names an unknown CRS ('{name}')."]
    return code.group(1), m.tolist(), notes


# Names used by the German surveying authorities (AdV) instead of EPSG codes.
_ADV_CRS = {
    "ETRS89_UTM31": "25831",
    "ETRS89_UTM32": "25832",
    "ETRS89_UTM33": "25833",
    "DE_DHHN92_NH": "5783",
    "DE_DHHN2016_NH": "7837",
}


def gml_crs(name: str) -> str | None:
    """Reads an srsName: EPSG URNs with or without a register version, URLs, or AdV names."""
    codes = re.findall(r"EPSG(?:[:/][\d.]*)?[:/](\d{4,6})\b", name)
    if not codes and "adv:crs" in name:
        parts = name.rsplit(":", 1)[-1].split("*")
        if all(p in _ADV_CRS for p in parts):
            codes = [_ADV_CRS[p] for p in parts]
    return "+".join(codes[:2]) or None


def _length_unit(u: Any) -> float:
    """Metres per IFC length unit."""
    if u.is_a("IfcConversionBasedUnit"):
        f = u.ConversionFactor
        return float(f.ValueComponent.wrappedValue) * _length_unit(f.UnitComponent)
    prefix = {None: 1.0, "KILO": 1e3, "DECI": 0.1, "CENTI": 0.01, "MILLI": 1e-3}
    return prefix[u.Prefix]


@register("ifc", "IFC", "mesh", (".ifc",), "Every product with geometry becomes a component")
def ifc(ctx: Ctx) -> Outcome:
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as elements

    try:
        model = ifcopenshell.open(str(ctx.src))
    except Exception as e:
        raise ImportFailed(f"The IFC file could not be read: {e}") from e
    if model is None or not model.by_type("IfcProject"):
        raise ImportFailed("The IFC file has no IfcProject")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    it = ifcopenshell.geom.iterator(settings, model, 2)
    col, failed = Collector(), 0
    products = len(model.by_type("IfcProduct"))
    if it.initialize():
        while True:
            shape = it.get()
            p = model.by_guid(shape.guid)
            if not p.is_a("IfcOpeningElement") and not p.is_a("IfcSpace"):
                g = shape.geometry
                v = np.array(g.verts, dtype=np.float64).reshape(-1, 3)
                f = np.array(g.faces, dtype=np.int64).reshape(-1, 3)
                palette = [
                    [m.diffuse.r(), m.diffuse.g(), m.diffuse.b(), 1 - (m.transparency or 0)]
                    for m in g.materials
                ]
                color = np.tile([0.75, 0.77, 0.78, 1.0], (len(f), 1))
                mid = np.array(g.material_ids, dtype=int)
                if palette and len(mid) == len(f):
                    arr = np.nan_to_num(np.array(palette), nan=1.0)
                    color[mid >= 0] = arr[mid[mid >= 0]]
                if len(f):
                    psets = elements.get_psets(p)
                    storey = elements.get_container(p)
                    props = {
                        "ifc_class": p.is_a(),
                        "tag": getattr(p, "Tag", None),
                        "container": storey.Name if storey else None,
                        "property_sets": json.loads(json.dumps(psets, default=str)),
                    }
                    col.add(
                        p.GlobalId,
                        p.Name or p.is_a(),
                        p.is_a(),
                        v,
                        f,
                        (color * 255).clip(0, 255),
                        props,
                    )
                else:
                    failed += 1
            ctx.progress(min(0.9, it.progress() / 100), f"Converted {len(col.components)} elements")
            if not it.next():
                break
    crs, transform, notes = _ifc_georeference(model)
    if failed:
        notes.append(f"{failed} elements produced no geometry.")
    if crs is None and transform is None:
        notes.append("The model has no map conversion; it needs to be positioned by hand.")
    meta = col.write(ctx, {"ifc_schema": model.schema, "ifc_products": products})
    return Outcome(meta, crs, transform, CAPS, notes)


# --- CityGML -------------------------------------------------------------------------------------

GML_COLORS = {"RoofSurface": [178, 74, 60, 255], "GroundSurface": [120, 120, 120, 255]}
WALL = [214, 208, 196, 255]


def triangulate(rings: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Triangulate a planar 3D polygon with holes by projecting it along its main normal axis."""
    import mapbox_earcut as earcut

    outer = rings[0]
    n = np.cross(outer, np.roll(outer, -1, axis=0)).sum(0) if len(outer) else np.zeros(3)
    centred = outer - outer.mean(0)
    n = np.cross(centred, np.roll(centred, -1, axis=0)).sum(0)
    drop = int(np.argmax(np.abs(n)))
    keep = [a for a in range(3) if a != drop]
    v = np.vstack(rings)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    f = earcut.triangulate_float64((v - v[0])[:, keep], ends).reshape(-1, 3).astype(np.int64)
    if len(f):
        t = v[f]
        if (np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]).sum(0) @ n) < 0:
            f = f[:, ::-1]
    return v, f


@register(
    "citygml", "CityGML", "mesh", (".gml", ".xml", ".zip"), "Highest LoD of each object is used"
)
def citygml(ctx: Ctx) -> Outcome:
    from lxml import etree

    path = _main_file(ctx, (".gml", ".xml"))
    col = Collector()
    srs: str | None = None
    lods: dict[str, int] = {}
    skipped = 0
    size = path.stat().st_size

    def local(e: Any) -> str:
        return etree.QName(e).localname if isinstance(e.tag, str) else ""

    def ring(e: Any) -> np.ndarray | None:
        nums: list[float] = []
        for p in e.iter():
            if local(p) in ("posList", "pos"):
                nums += [float(x) for x in (p.text or "").split()]
        a: Any = np.array(nums, dtype=np.float64)
        if len(a) < 12 or len(a) % 3:
            return None
        a = a.reshape(-1, 3)
        return a[:-1] if np.array_equal(a[0], a[-1]) else a

    try:
        with path.open("rb") as fh:
            context = etree.iterparse(
                fh,
                events=("start", "end"),
                resolve_entities=False,
                no_network=True,
                huge_tree=False,
            )
            for event, el in context:
                if event == "start":
                    if srs is None and el.get("srsName"):
                        srs = gml_crs(el.get("srsName"))
                    continue
                if local(el) != "cityObjectMember":
                    continue
                obj = next((c for c in el if isinstance(c.tag, str)), None)
                if obj is not None:
                    by_lod: dict[str, list[tuple[Any, str]]] = {}
                    for poly in obj.iter("{*}Polygon"):
                        lod, surface = "0", "WallSurface"
                        for a in poly.iterancestors():
                            nm = local(a)
                            if (hit := re.match(r"lod(\d)", nm)) and lod == "0":
                                lod = hit.group(1)
                            if nm.endswith("Surface") and nm in (*GML_COLORS, "WallSurface"):
                                surface = nm
                            if a is obj:
                                break
                        by_lod.setdefault(lod, []).append((poly, surface))
                    if by_lod:
                        lod = max(by_lod)
                        vs, fs, cs, at = [], [], [], 0
                        for poly, surface in by_lod[lod]:
                            rings = []
                            for part in poly:
                                if local(part) in ("exterior", "interior"):
                                    r = ring(part)
                                    if r is not None:
                                        rings.append(r)
                            if not rings:
                                skipped += 1
                                continue
                            v, f = triangulate(rings)
                            vs.append(v)
                            fs.append(f + at)
                            cs.append(np.tile(GML_COLORS.get(surface, WALL), (len(f), 1)))
                            at += len(v)
                        props: dict[str, Any] = {"lod": int(lod)}
                        for c in obj:
                            if not isinstance(c.tag, str):
                                continue
                            if len(c) == 0 and (c.text or "").strip():
                                props[local(c)] = c.text.strip()[:300]
                            elif local(c).endswith("Attribute") and len(c) and c.get("name"):
                                props[c.get("name")] = (c[0].text or "").strip()[:300]
                        if vs:
                            gid = (
                                obj.get("{http://www.opengis.net/gml}id")
                                or obj.get("{http://www.opengis.net/gml/3.2}id")
                                or f"object-{len(col.components)}"
                            )
                            name = props.get("name") or gid
                            col.add(
                                gid,
                                str(name),
                                local(obj),
                                np.vstack(vs),
                                np.vstack(fs),
                                np.vstack(cs),
                                props,
                            )
                            lods[lod] = lods.get(lod, 0) + 1
                el.clear()
                while el.getprevious() is not None:
                    del el.getparent()[0]
                ctx.progress(min(0.9, fh.tell() / size), f"Read {len(col.components)} city objects")
    except etree.XMLSyntaxError as e:
        raise ImportFailed(f"The CityGML file is damaged: {e}") from e
    except ValueError as e:
        raise ImportFailed(f"The CityGML geometry is invalid: {e}") from e
    notes = [f"{skipped} polygons were degenerate and left out."] if skipped else []
    meta = col.write(ctx, {"lod_counts": lods})
    return Outcome(meta, srs, None, [*CAPS, "footprints"], notes)
