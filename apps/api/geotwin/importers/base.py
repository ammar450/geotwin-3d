"""Importer registry: format detection, capability declaration and the import contract."""

import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class Cancelled(Exception):
    """Raised from a progress callback when the user cancelled the job."""


class ImportFailed(ValueError):
    """The file is unsupported, damaged or unsafe. The message is shown to the user."""


@dataclass
class Ctx:
    src: Path
    filename: str
    norm: Path
    render: Path
    options: dict[str, Any] = field(default_factory=dict)
    progress: Callable[[float, str], None] = lambda p, m: None


@dataclass
class Outcome:
    """What an importer learned. `crs` is only set when the file itself (or its format) says so."""

    meta: dict[str, Any]
    crs: str | None = None
    transform: list[list[float]] | None = None
    capabilities: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Hints for the CRS dialog. Never applied without the user's confirmation.
    crs_suggestion: str | None = None


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    kind: str
    extensions: tuple[str, ...]
    run: Callable[[Ctx], Outcome]
    note: str = ""


REGISTRY: dict[str, Format] = {}


def register(
    key: str, label: str, kind: str, extensions: tuple[str, ...], note: str = ""
) -> Callable[[Callable[[Ctx], Outcome]], Callable[[Ctx], Outcome]]:
    def deco(fn: Callable[[Ctx], Outcome]) -> Callable[[Ctx], Outcome]:
        REGISTRY[key] = Format(key, label, kind, extensions, fn, note)
        return fn

    return deco


# Listed so that clients can explain why a file is refused.
UNSUPPORTED = {
    ".splat": "Raw .splat files are not supported yet. Export the scene as a Gaussian PLY.",
    ".spz": "SPZ splats are not supported yet. Export the scene as a Gaussian PLY.",
    ".dwg": "DWG is a proprietary format. Export DXF, IFC or GeoPackage instead.",
    ".rvt": "Revit files are proprietary. Export IFC instead.",
    ".rar": "Use a ZIP archive.",
    ".7z": "Use a ZIP archive.",
}


def _ply_kind(head: bytes) -> str:
    text = head.split(b"end_header")[0]
    if b"f_dc_0" in text and b"scale_0" in text:
        return "gsplat"
    for line in text.splitlines():
        if line.startswith(b"element face") and line.split()[-1] != b"0":
            return "ply_mesh"
    return "ply"


def _zip_kind(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            names = [n.lower() for n in z.namelist() if not n.endswith("/")]
    except zipfile.BadZipFile as e:
        raise ImportFailed("The ZIP archive is damaged") from e
    base = [n.rsplit("/", 1)[-1] for n in names]
    if "tileset.json" in base:
        return "tiles3d"
    for ext, kind in (
        (".shp", "shapefile"),
        (".gltf", "gltf"),
        (".obj", "obj"),
        (".gml", "citygml"),
    ):
        if any(n.endswith(ext) for n in base):
            return kind
    if any(n.endswith((".jpg", ".jpeg")) for n in base):
        return "imagery"
    raise ImportFailed(
        "The archive holds no supported data (shapefile, 3D Tiles, glTF/OBJ, CityGML or photos)"
    )


def detect(path: Path, filename: str) -> Format:
    """Identify a file by content first and by extension second. A mismatch is an error."""
    ext = Path(filename.lower()).suffix
    with path.open("rb") as f:
        head = f.read(8192)
    if not head:
        raise ImportFailed("The file is empty")
    if ext in UNSUPPORTED:
        raise ImportFailed(UNSUPPORTED[ext])
    text = head.lstrip(b"\xef\xbb\xbf \r\n\t")
    key = None
    if head[:4] == b"LASF":
        # The COPC info VLR is always first, directly after the 375-byte LAS 1.4 header.
        key = "copc" if head[377:381] == b"copc" else ("laz" if head[104] & 0x80 else "las")
    elif head[:4] == b"PK\x03\x04":
        key = "kmz" if ext == ".kmz" else _zip_kind(path)
    elif head[:8] == b"ASTM-E57":
        key = "e57"
    elif head[:3] == b"ply":
        key = _ply_kind(head)
    elif head[:4] == b"glTF":
        key = "glb"
    elif head[:4] in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
        key = "geotiff"
    elif head[:15] == b"SQLite format 3":
        key = "gpkg"
    elif head[:3] == b"\xff\xd8\xff":
        key = "imagery"
    elif text[:13].upper() == b"ISO-10303-21;":
        key = "ifc"
    elif text[:1] == b"<":
        if b"opengis.net/kml" in head or ext == ".kml":
            key = "kml"
        elif b"citygml" in head.lower():
            key = "citygml"
    elif text[:1] == b"{":
        key = "gltf" if ext == ".gltf" else ("geojson" if ext in (".geojson", ".json") else None)
    elif ext == ".obj":
        key = "obj"
    elif ext in (".csv", ".tsv", ".txt") and b"\0" not in head:
        key = "csv"
    if key is None or key not in REGISTRY:
        raise ImportFailed(
            f"Unsupported or damaged file: the content of '{ext or 'this file'}' was not recognised"
        )
    fmt = REGISTRY[key]
    if ext not in fmt.extensions:
        raise ImportFailed(
            f"The file content is {fmt.label} but its extension is '{ext or 'missing'}'"
        )
    return fmt
