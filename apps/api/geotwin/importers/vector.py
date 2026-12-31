"""Vector data, rasters, 3D Tiles packages and geotagged photos."""

import csv
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from ..config import get_settings
from ..storage import extract_zip
from .base import Ctx, ImportFailed, Outcome, register

VECTOR_CAPS = ["features", "attribute_query", "buffer", "proximity", "intersection"]
BATCH = 2000


def vector_source(src: Path, norm: Path) -> Path:
    """The file GDAL should open. Shapefiles arrive zipped and are unpacked once."""
    named = norm / "source.json"
    return norm / json.loads(named.read_text())["path"] if named.exists() else src


def _main_kml(files: list[Path], root: Path) -> Path:
    """doc.kml by convention, otherwise the only or first KML at the top."""
    found = sorted(
        (p for p in files if p.suffix.lower() == ".kml"),
        key=lambda p: (len(p.relative_to(root).parts), p.name.lower() != "doc.kml", p.name),
    )
    if not found:
        raise ImportFailed("The KMZ archive holds no KML file")
    return found[0]


def _prepare(ctx: Ctx, suffix: str) -> Path:
    if suffix == ".shp":
        files = extract_zip(ctx.src, ctx.norm / "bundle")
        shp = [p for p in files if p.suffix.lower() == ".shp"]
        if len(shp) != 1:
            raise ImportFailed(f"The archive must hold exactly one shapefile, found {len(shp)}")
        path = shp[0]
    elif suffix == ".kmz":
        root = ctx.norm / "bundle"
        path = _main_kml(extract_zip(ctx.src, root), root)
    else:
        # GDAL picks its driver partly by extension, and raw files are stored without one.
        path = ctx.norm / f"source{suffix}"
        shutil.copyfile(ctx.src, path)
    (ctx.norm / "source.json").write_text(
        json.dumps({"path": path.relative_to(ctx.norm).as_posix()})
    )
    return path


def _ogr(ctx: Ctx, suffix: str, prepared: bool = False) -> Outcome:
    import pyogrio

    path = vector_source(ctx.src, ctx.norm) if prepared else _prepare(ctx, suffix)
    try:
        layers = [str(r[0]) for r in pyogrio.list_layers(path)]
        layer = ctx.options.get("layer") or (layers[0] if layers else None)
        if layer not in layers:
            raise ImportFailed(f"Layer '{layer}' does not exist. Available: {', '.join(layers)}")
        info = pyogrio.read_info(
            path, layer=layer, force_feature_count=True, force_total_bounds=True
        )
    except pyogrio.errors.DataSourceError as e:
        raise ImportFailed(f"The vector file could not be read: {e}") from e
    n = int(info["features"])
    if n == 0:
        raise ImportFailed("The layer contains no features")
    if n > get_settings().max_vector_features:
        raise ImportFailed(f"The layer has {n:,} features, more than the configured limit")
    notes = []
    if len(layers) > 1:
        notes.append(
            f"Imported layer '{layer}'. Other layers: {', '.join(x for x in layers if x != layer)}"
        )
    meta = {
        "features": n,
        "geometry_type": info["geometry_type"],
        "fields": [str(f) for f in info["fields"]],
        "layer": layer,
        "layers": layers,
        "bounds": None
        if info["total_bounds"] is None
        else [
            *map(float, info["total_bounds"][:2]),
            0.0,
            *map(float, info["total_bounds"][2:]),
            0.0,
        ],
    }
    return Outcome(meta, info["crs"], None, VECTOR_CAPS, notes)


@register("geojson", "GeoJSON", "vector", (".geojson", ".json"))
def geojson(ctx: Ctx) -> Outcome:
    return _ogr(ctx, ".geojson")  # RFC 7946 fixes WGS 84; GDAL honours older 'crs' members


@register("shapefile", "Shapefile", "vector", (".zip",), "Zip the .shp with .shx, .dbf and .prj")
def shapefile(ctx: Ctx) -> Outcome:
    return _ogr(ctx, ".shp")


@register("gpkg", "GeoPackage", "vector", (".gpkg",))
def gpkg(ctx: Ctx) -> Outcome:
    return _ogr(ctx, ".gpkg")


def _no_entities(path: Path) -> None:
    if b"<!ENTITY" in path.read_bytes()[:65536]:
        raise ImportFailed("KML files with entity declarations are refused")


@register("kml", "KML", "vector", (".kml",))
def kml(ctx: Ctx) -> Outcome:
    _no_entities(ctx.src)
    return _ogr(ctx, ".kml")


@register("kmz", "KMZ", "vector", (".kmz",), "Places, lines and areas. Pictures are not shown")
def kmz(ctx: Ctx) -> Outcome:
    _no_entities(_prepare(ctx, ".kmz"))
    out = _ogr(ctx, ".kmz", prepared=True)
    out.warnings.append("Pictures and 3D models inside the KMZ are not imported")
    return out


LON, LAT = ("lon", "longitude", "long", "lng"), ("lat", "latitude")
EAST, NORTH = (
    ("x", "easting", "east", "e", "rechtswert"),
    ("y", "northing", "north", "n", "hochwert"),
)
UP = ("z", "height", "elevation", "h", "altitude", "alt")


@register("csv", "CSV with coordinates", "vector", (".csv", ".tsv", ".txt"))
def csv_points(ctx: Ctx) -> Outcome:
    text = ctx.src.read_bytes()
    try:
        body = text.decode("utf-8-sig")
    except UnicodeDecodeError:
        body = text.decode("latin-1")
    try:
        dialect: Any = csv.Sniffer().sniff(body[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = csv.DictReader(body.splitlines(), dialect=dialect)
    names = {(n or "").strip().lower(): n for n in rows.fieldnames or []}

    def column(option: str, candidates: tuple[str, ...]) -> str | None:
        asked = ctx.options.get(option)
        if asked:
            if asked not in names.values():
                raise ImportFailed(f"Column '{asked}' does not exist")
            return str(asked)
        return next((names[c] for c in candidates if c in names), None)

    geographic = any(c in names for c in LON) and any(c in names for c in LAT)
    x = column("x", LON if geographic else EAST)
    y = column("y", LAT if geographic else NORTH)
    z = column("z", UP)
    if not x or not y:
        raise ImportFailed(
            "No coordinate columns found. Use lon/lat or x/y, or name the columns when importing. "
            f"Columns: {', '.join(names.values()) or 'none'}"
        )
    features: list[dict[str, Any]] = []
    bad = 0
    for r in rows:
        try:
            c = [float(str(r[k]).replace(",", ".")) for k in (x, y, *([z] if z else []))]
            if not np.isfinite(c).all():
                raise ValueError
        except (ValueError, TypeError):
            bad += 1
            continue
        props = {k: v for k, v in r.items() if k and k not in (x, y, z)}
        features.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": "Point", "coordinates": c},
            }
        )
    if not features:
        raise ImportFailed("No row has valid numeric coordinates")
    # `x_`: GDAL drops a member called 'crs'; the CRS question is settled separately.
    (ctx.norm / "source.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features})
    )
    (ctx.norm / "source.json").write_text(json.dumps({"path": "source.geojson"}))
    pts = np.array([[*f["geometry"]["coordinates"], 0.0][:3] for f in features])
    notes = [f"{bad} rows without valid coordinates were skipped."] if bad else []
    meta = {
        "features": len(features),
        "geometry_type": "Point",
        "fields": [n for n in names.values() if n not in (x, y, z)],
        "columns": {"x": x, "y": y, "z": z},
        "bounds": [*pts.min(0).tolist(), *pts.max(0).tolist()],
    }
    return Outcome(meta, None, None, VECTOR_CAPS, notes, "4326" if geographic else None)


def _plain(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, (float, np.floating)):
        return float(v) if np.isfinite(v) else None
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    s = str(v)
    return None if s in ("NaT", "nan", "<NA>") else s


def iter_features(
    path: Path, layer: str | None, total: int
) -> Iterator[list[tuple[int, Any, dict]]]:
    """Batches of (fid, shapely geometry in source CRS, properties)."""
    import pyogrio

    for start in range(0, total, BATCH):
        df = pyogrio.read_dataframe(
            path, layer=layer, skip_features=start, max_features=BATCH, datetime_as_string=True
        )
        if df.empty:
            return
        cols = [c for c in df.columns if c != "geometry"]
        records = df[cols].to_dict("records") if cols else [{}] * len(df)
        yield [
            (start + i, g, {str(k): _plain(v) for k, v in r.items()})
            for i, (g, r) in enumerate(zip(df.geometry, records, strict=True))
        ]


# --- Raster --------------------------------------------------------------------------------------


@register("geotiff", "GeoTIFF / COG", "raster", (".tif", ".tiff"))
def geotiff(ctx: Ctx) -> Outcome:
    import rasterio
    from rasterio._err import CPLE_BaseError
    from rasterio.shutil import copy as rio_copy

    try:
        with rasterio.open(ctx.src, driver="GTiff") as s:
            if s.width * s.height > 4_000_000_000:
                raise ImportFailed("The raster is larger than 4 gigapixels")
            has_map = bool(s.colorinterp and s.colorinterp[0].name == "palette")
            single = (
                s.count == 1
                and not has_map
                and s.dtypes[0] in ("float32", "float64", "int16", "int32")
            )
            role = ctx.options.get("role") or ("dem" if single else "image")
            if role not in ("dem", "image"):
                raise ImportFailed("The raster role must be 'dem' or 'image'")
            georef = not s.transform.is_identity
            crs = s.crs.to_wkt() if s.crs and georef else None
            bounds = s.bounds
            ctx.progress(0.2, "Building a cloud-optimised copy")
            target = ctx.norm / "raster.tif"
            rio_copy(
                s,
                target,
                driver="COG",
                COMPRESS="DEFLATE",
                BIGTIFF="IF_SAFER",
                OVERVIEW_RESAMPLING="AVERAGE" if not has_map else "NEAREST",
            )
            meta: dict[str, Any] = {
                "width": s.width,
                "height": s.height,
                "bands": s.count,
                "dtype": s.dtypes[0],
                "nodata": _plain(s.nodata),
                "resolution": [abs(s.transform.a), abs(s.transform.e)],
                "role": role,
            }
        ctx.progress(0.7, "Computing statistics")
        with rasterio.open(target) as s:
            f = max(1, int(max(s.width, s.height) / 2048))
            a = s.read(1, masked=True, out_shape=(max(1, s.height // f), max(1, s.width // f)))
            a = np.ma.masked_invalid(a.astype("f8"))
            if a.count() == 0:
                raise ImportFailed("The raster holds only nodata values")
            v = a.compressed()
            meta |= {
                "min": float(v.min()),
                "max": float(v.max()),
                "mean": float(v.mean()),
                "p02": float(np.percentile(v, 2)),
                "p98": float(np.percentile(v, 98)),
                "valid_ratio": float(a.count() / a.size),
                "stats_from_overview": f > 1,
            }
            z = [meta["min"], meta["max"]] if role == "dem" else [0.0, 0.0]
            meta["bounds"] = [bounds.left, bounds.bottom, z[0], bounds.right, bounds.top, z[1]]
    except (rasterio.errors.RasterioError, CPLE_BaseError) as e:
        raise ImportFailed(f"The GeoTIFF is damaged: {e}") from e
    notes = []
    if not georef:
        notes.append(
            "The image has no georeference (no geotransform), so it cannot be placed on a map."
        )
    caps = ["raster"]
    if role == "dem":
        caps += ["elevation", "profile", "volume", "cut_fill", "dem_diff", "terrain"]
    return Outcome(meta, crs, None, caps, notes)


# --- 3D Tiles ------------------------------------------------------------------------------------


def _uris(node: dict[str, Any]) -> Iterator[str]:
    for c in [node.get("content"), *node.get("contents", [])]:
        if c:
            yield c.get("uri") or c.get("url") or ""
    for k in node.get("children", []):
        yield from _uris(k)


@register("tiles3d", "OGC 3D Tiles", "tiles3d", (".zip",), "Zip the folder holding tileset.json")
def tiles3d(ctx: Ctx) -> Outcome:
    from ..storage import resolve_inside

    files = extract_zip(ctx.src, ctx.render / "tiles")
    main = min((p for p in files if p.name == "tileset.json"), key=lambda p: len(p.parts))
    missing = []
    try:
        for ts_path in (
            p for p in files if p.suffix == ".json" and p.stat().st_size < 100 * 1024**2
        ):
            ts = json.loads(ts_path.read_text("utf-8"))
            if not isinstance(ts, dict) or "root" not in ts:
                continue
            for uri in _uris(ts["root"]):
                if "://" in uri or uri.startswith("//"):
                    raise ImportFailed("The tileset loads content from external URLs")
                if (
                    "{" not in uri
                    and not resolve_inside(
                        ctx.render / "tiles",
                        str((ts_path.parent / uri.split("?")[0]).relative_to(ctx.render / "tiles")),
                    ).is_file()
                ):
                    missing.append(uri)
        ts = json.loads(main.read_text("utf-8"))
        root = ts["root"]
        volume = root["boundingVolume"]
        version = ts["asset"]["version"]
    except (KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ImportFailed(f"tileset.json is invalid: {e!r}") from e
    if missing:
        raise ImportFailed(
            f"The tileset refers to {len(missing)} missing files, e.g. '{missing[0]}'"
        )
    m = np.array(root.get("transform", np.eye(4).ravel()), dtype=float).reshape(4, 4).T
    bounds = None
    if "region" in volume:
        west, south, east, north, lo, hi = volume["region"]
        bounds = [*np.degrees([west, south]).tolist(), lo, *np.degrees([east, north]).tolist(), hi]
    else:
        from ..geo.crs import ecef_to_geographic

        if "box" in volume:
            b = np.array(volume["box"], dtype=float)
            c, r = b[:3], float(np.linalg.norm(b[3:].reshape(3, 3), axis=1).sum())
        else:
            c, r = np.array(volume["sphere"][:3], dtype=float), float(volume["sphere"][3])
        c = (m @ [*c, 1])[:3]
        if np.linalg.norm(c) > 6.2e6:
            lon, lat, h = ecef_to_geographic(c[None])[0]
            d = np.degrees(r / 6.371e6)
            dl = d / max(np.cos(np.radians(lat)), 0.01)
            bounds = [lon - dl, lat - d, h - r, lon + dl, lat + d, h + r]
    notes = []
    if bounds is None:
        notes.append("The tileset is in local coordinates. It cannot be shown on the globe as is.")
    meta = {
        "tiles_version": version,
        "files": len(files),
        "bounds": bounds,
        "tileset": main.relative_to(ctx.render).as_posix(),
    }
    return Outcome(meta, "4979" if bounds else None, None, ["tiles3d"], notes)


# --- Photos --------------------------------------------------------------------------------------


def _dms(v: Any, ref: str) -> float:
    d, m, s = (float(x) for x in v)
    return (d + m / 60 + s / 3600) * (-1 if ref in ("S", "W") else 1)


@register(
    "imagery",
    "Geotagged photos",
    "imagery",
    (".jpg", ".jpeg", ".zip"),
    "Positions come from EXIF GPS",
)
def imagery(ctx: Ctx) -> Outcome:
    from PIL import Image, ImageOps, UnidentifiedImageError
    from PIL.ExifTags import GPS, IFD, Base

    with ctx.src.open("rb") as f:
        zipped = f.read(2) == b"PK"
    files = extract_zip(ctx.src, ctx.norm / "photos") if zipped else [ctx.src]
    files = [p for p in files if not zipped or p.suffix.lower() in (".jpg", ".jpeg")]
    thumbs = ctx.render / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    features: list[dict[str, Any]] = []
    untagged = broken = 0
    for i, p in enumerate(files):
        try:
            with Image.open(p, formats=["JPEG"]) as im:
                exif = im.getexif()
                gps, sub = exif.get_ifd(IFD.GPSInfo), exif.get_ifd(IFD.Exif)
                size = im.size
                im.draft("RGB", (1024, 1024))
                small = ImageOps.exif_transpose(im).convert("RGB")
                small.thumbnail((640, 640))
                small.save(thumbs / f"{i}.jpg", quality=80)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
            broken += 1
            continue
        try:
            lon = _dms(gps[GPS.GPSLongitude], gps[GPS.GPSLongitudeRef])
            lat = _dms(gps[GPS.GPSLatitude], gps[GPS.GPSLatitudeRef])
            alt = float(gps.get(GPS.GPSAltitude, 0.0))
            if gps.get(GPS.GPSAltitudeRef) in (1, b"\x01"):
                alt = -alt
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            untagged += 1
            continue
        props = {
            "name": ctx.filename if not zipped else p.name,
            "thumbnail": f"thumbs/{i}.jpg",
            "taken_at": str(sub.get(Base.DateTimeOriginal) or exif.get(Base.DateTime) or ""),
            "camera": " ".join(str(exif.get(t) or "") for t in (Base.Make, Base.Model)).strip(),
            "focal_length_mm": _plain(float(sub[Base.FocalLength]))
            if Base.FocalLength in sub
            else None,
            "width": size[0],
            "height": size[1],
        }
        features.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": "Point", "coordinates": [lon, lat, alt]},
            }
        )
        ctx.progress((i + 1) / len(files), f"Read {i + 1} of {len(files)} photos")
    if not features:
        raise ImportFailed(
            f"No photo has a GPS position ({untagged} without GPS, {broken} unreadable)"
        )
    (ctx.norm / "source.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features})
    )
    (ctx.norm / "source.json").write_text(json.dumps({"path": "source.geojson"}))
    pts = np.array([f["geometry"]["coordinates"] for f in features])
    notes = []
    if untagged or broken:
        notes.append(f"Skipped {untagged} photos without GPS and {broken} unreadable files.")
    meta = {
        "features": len(features),
        "photos": len(features),
        "geometry_type": "Point",
        "bounds": [*pts.min(0).tolist(), *pts.max(0).tolist()],
        "layer": None,
    }
    # The EXIF standard defines GPS tags in WGS 84 unless GPSMapDatum says otherwise.
    return Outcome(meta, "4326", None, ["features", "photos"], notes)
