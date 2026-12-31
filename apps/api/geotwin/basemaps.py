"""Background maps: built-in providers, offline map files and services chosen by a project.

The server never fetches a map service. The browser does, and the Content-Security-Policy of the
gateway limits it to GEOTWIN_MAP_HOSTS, so an address from a user cannot reach other machines.
"""

import re
import struct
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import Field, model_validator

from .audit import audit
from .config import get_settings
from .routers.accounts import Body
from .security import CurrentUser, Db, Editor, Viewer

router = APIRouter()
BUNDLED = Path(__file__).parent / "example"
NAME = re.compile(r"^[\w-]{1,60}$")

BUILT_IN: list[dict[str, Any]] = [
    {
        "id": "osm",
        "name": "OpenStreetMap",
        "group": "street",
        "kind": "raster",
        "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "max_zoom": 19,
        "attribution": "© OpenStreetMap contributors",
    },
    {
        "id": "sentinel2",
        "name": "Satellite: Sentinel-2, 2017, 10 m",
        "group": "satellite",
        "kind": "raster",
        "url": "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2017_3857/default/g/{z}/{y}/{x}.jpg",
        "max_zoom": 14,
        "attribution": "Sentinel-2 cloudless by EOX (contains modified Copernicus Sentinel data "
        "2017), CC BY 4.0",
    },
]


def hosts() -> set[str]:
    return set(get_settings().map_hosts.lower().split())


def pmtiles_info(path: Path) -> dict[str, Any] | None:
    """Extent and depth from the fixed header of a PMTiles v3 file."""
    with path.open("rb") as f:
        h = f.read(127)
    if len(h) < 127 or h[:7] != b"PMTiles" or h[7] != 3 or h[99] != 1:  # 1 = vector tiles
        return None
    b = [v / 1e7 for v in struct.unpack("<4i", h[102:118])]
    return {"bounds": b, "max_zoom": h[101]}


def map_files() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for folder in (BUNDLED, get_settings().storage_root / "basemaps"):
        if folder.is_dir():
            found |= {p.stem: p for p in sorted(folder.glob("*.pmtiles")) if NAME.match(p.stem)}
    return found


def providers() -> list[dict[str, Any]]:
    out = []
    for name, path in map_files().items():
        info = pmtiles_info(path)
        if not info:
            continue
        label = name.replace("-", " ").replace("_", " ").capitalize()
        for theme in ("light", "dark"):
            out.append(
                {
                    "id": f"file:{name}:{theme}",
                    "name": f"{label}, {theme} (offline)",
                    "group": "street",
                    "kind": "pmtiles",
                    "theme": theme,
                    "url": f"/api/basemaps/{name}.pmtiles?v={path.stat().st_size}",
                    "attribution": "© OpenStreetMap contributors, Protomaps",
                    **info,
                }
            )
    allowed = hosts()
    return out + [b for b in BUILT_IN if urlsplit(b["url"]).hostname in allowed]


class ServiceIn(Body):
    """A map service. Its address must use a host the operator allows."""

    name: str = Field(min_length=1, max_length=100)
    type: Literal["xyz", "tms", "wms", "wmts"]
    url: str = Field(min_length=10, max_length=1000, pattern=r"^https?://\S+$")
    layer: str = Field(default="", max_length=200)
    style: str = Field(default="", max_length=100)
    matrix_set: str = Field(default="GoogleMapsCompatible", max_length=100)
    format: Literal["image/png", "image/jpeg"] = "image/jpeg"
    group: Literal["street", "satellite", "aerial"] = "aerial"
    attribution: str = Field(min_length=1, max_length=300)
    max_zoom: int = Field(default=19, ge=0, le=24)
    bounds: Annotated[list[float], Field(min_length=4, max_length=4)] | None = None

    @model_validator(mode="after")
    def check(self) -> "ServiceIn":
        host = (urlsplit(self.url).hostname or "").lower()
        if host not in hosts():
            raise ValueError(
                f"The host '{host}' is not allowed. The operator can add it to GEOTWIN_MAP_HOSTS."
            )
        if urlsplit(self.url).username or urlsplit(self.url).password:
            raise ValueError("The address must not contain a password")
        if self.type in ("xyz", "tms") and not all(k in self.url for k in ("{z}", "{x}", "{y}")):
            raise ValueError("A tile address needs {z}, {x} and {y}")
        if self.type in ("wms", "wmts") and not self.layer:
            raise ValueError("Name the layer of the service")
        b = self.bounds
        if b and not (-180 <= b[0] < b[2] <= 180 and -90 <= b[1] < b[3] <= 90):
            raise ValueError("The extent must be west, south, east, north in degrees")
        return self


def template(s: ServiceIn) -> str:
    """One tile address for both map engines. `{bbox}` is Web Mercator metres."""
    if s.type in ("xyz", "tms"):
        return s.url
    base = s.url + ("" if s.url.endswith(("?", "&")) else "&" if "?" in s.url else "?")
    layer, style = quote(s.layer, safe=","), quote(s.style)
    if s.type == "wms":
        return (
            f"{base}SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS={layer}&STYLES={style}"
            f"&CRS=EPSG:3857&BBOX={{bbox}}&WIDTH=512&HEIGHT=512&FORMAT={s.format}"
        )
    return (
        f"{base}SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&LAYER={layer}&STYLE={style}"
        f"&TILEMATRIXSET={quote(s.matrix_set)}&TILEMATRIX={{z}}&TILEROW={{y}}&TILECOL={{x}}"
        f"&FORMAT={s.format}"
    )


def service(s: dict[str, Any]) -> dict[str, Any]:
    v = ServiceIn.model_construct(**s)
    return {
        "id": f"own:{v.name}",
        "name": v.name,
        "group": v.group,
        "kind": "raster",
        "url": template(v),
        "tms": v.type == "tms",
        "tile_size": 512 if v.type == "wms" else 256,
        "max_zoom": v.max_zoom,
        "bounds": v.bounds,
        "attribution": v.attribution,
        "own": True,
    }


@router.get("/projects/{pid}/basemaps")
def list_basemaps(a: Viewer) -> dict[str, Any]:
    s, allowed = get_settings(), hosts()
    own = [
        service(x)
        for x in a.project.settings.get("basemaps", [])
        if (urlsplit(x["url"]).hostname or "").lower() in allowed
    ]
    return {
        "basemaps": own + providers(),
        "hosts": sorted(allowed),
        "google_key": s.google_maps_key or None,
        "ion_token": s.cesium_ion_token or None,
    }


@router.post("/projects/{pid}/basemaps", status_code=201)
def add_basemap(a: Editor, body: ServiceIn, db: Db) -> dict[str, Any]:
    kept = [x for x in a.project.settings.get("basemaps", []) if x["name"] != body.name]
    if len(kept) >= 20:
        raise HTTPException(422, "A project can hold 20 map services")
    a.project.settings = {**a.project.settings, "basemaps": [*kept, body.model_dump()]}
    audit(db, a.user, "create", "basemap", a.project.id, a.project, name=body.name)
    db.commit()
    return service(body.model_dump())


@router.delete("/projects/{pid}/basemaps/{name}", status_code=204)
def delete_basemap(a: Editor, name: str, db: Db) -> None:
    old = a.project.settings.get("basemaps", [])
    kept = [x for x in old if x["name"] != name]
    if len(kept) == len(old):
        raise HTTPException(404, "Map service not found")
    a.project.settings = {**a.project.settings, "basemaps": kept}
    audit(db, a.user, "delete", "basemap", a.project.id, a.project, name=name)
    db.commit()


@router.get("/basemaps/{name}.pmtiles")
def map_file(user: CurrentUser, name: str) -> FileResponse:
    """Answers range requests, so the browser reads only the tiles it needs."""
    path = map_files().get(name)
    if path is None:
        raise HTTPException(404, "Map file not found")
    return FileResponse(
        path,
        media_type="application/vnd.pmtiles",
        headers={"Cache-Control": "private, max-age=604800"},
    )
