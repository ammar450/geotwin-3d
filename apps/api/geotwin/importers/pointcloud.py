"""Point clouds are normalised to memory-mapped arrays in source coordinates (float64)."""

import warnings as pywarnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import laspy
import numpy as np
from numpy.lib.format import open_memmap

from ..config import get_settings
from ..geo.splats import FIELDS, SH_COEFFICIENTS, Splats, decode_spz
from .base import Ctx, ImportFailed, Outcome, register

CHUNK = 1_000_000
PREVIEW_POINTS = 150_000
SH_C0 = 0.28209479177387814
CAPS = ["pointcloud", "elevation", "profile", "cross_section", "gridding", "clearance", "change"]


class Writer:
    """Fills xyz/rgb/classification/intensity arrays without holding the cloud in memory."""

    def __init__(self, ctx: Ctx, n: int, rgb: bool, cls: bool, intensity: bool) -> None:
        if n <= 0:
            raise ImportFailed("The point cloud contains no points")
        limit = get_settings().max_points
        if n > limit:
            raise ImportFailed(f"The cloud has {n:,} points; the configured limit is {limit:,}")
        self.ctx, self.n, self.at = ctx, n, 0

        def make(name: str, dtype: str, shape: tuple[int, ...]) -> Any:
            return open_memmap(ctx.norm / f"{name}.npy", "w+", dtype, shape)

        self.xyz = make("xyz", "<f8", (n, 3))
        self.rgb = make("rgb", "u1", (n, 3)) if rgb else None
        self.cls = make("cls", "u1", (n,)) if cls else None
        self.intensity = make("intensity", "<u2", (n,)) if intensity else None
        self.lo, self.hi = np.full(3, np.inf), np.full(3, -np.inf)
        self.classes = np.zeros(256, dtype=np.int64)
        self.dropped = 0

    def add(self, xyz: np.ndarray, rgb: Any = None, cls: Any = None, intensity: Any = None) -> None:
        ok = np.isfinite(xyz).all(1)
        if not ok.all():
            self.dropped += int((~ok).sum())
            xyz = xyz[ok]
            rgb, cls, intensity = (None if a is None else a[ok] for a in (rgb, cls, intensity))
        if not len(xyz):
            return
        s = slice(self.at, self.at + len(xyz))
        self.xyz[s] = xyz
        if self.rgb is not None and rgb is not None:
            self.rgb[s] = rgb
        if self.cls is not None and cls is not None:
            self.cls[s] = cls
            self.classes += np.bincount(cls, minlength=256)
        if self.intensity is not None and intensity is not None:
            self.intensity[s] = intensity
        self.lo, self.hi = np.minimum(self.lo, xyz.min(0)), np.maximum(self.hi, xyz.max(0))
        self.at += len(xyz)
        self.ctx.progress(self.at / self.n, f"Read {self.at:,} of {self.n:,} points")

    def finish(self, extra: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        notes = []
        if self.at == 0:
            raise ImportFailed("The point cloud contains no valid points")
        if self.at < self.n:
            notes.append(f"{self.n - self.at:,} points were invalid or missing and were left out.")
        area = float(np.prod(np.maximum((self.hi - self.lo)[:2], 1e-9)))
        for a in (self.xyz, self.rgb, self.cls, self.intensity):
            if a is not None:
                a.flush()
        write_preview(self.ctx.render, self.xyz, self.rgb, self.at, self.lo, self.hi)
        meta = {
            "points": self.at,
            "bounds": [*self.lo.tolist(), *self.hi.tolist()],
            "density_per_unit2": self.at / area,
            "has_rgb": self.rgb is not None,
            "has_intensity": self.intensity is not None,
            "classes": {str(i): int(c) for i, c in enumerate(self.classes) if c},
            **extra,
        }
        return meta, notes


def write_preview(out: Path, xyz: Any, rgb: Any, n: int, lo: np.ndarray, hi: np.ndarray) -> None:
    """Small local-frame sample for the coordinate-free viewer: f32 xyz then u8 rgb."""
    pick = np.arange(0, n, max(1, n // PREVIEW_POINTS))[:PREVIEW_POINTS]
    c = (lo + hi) / 2
    pos = (np.asarray(xyz[pick]) - c).astype("<f4")
    if rgb is not None:
        col = np.asarray(rgb[pick])
    else:
        t = ((pos[:, 2] + (hi - lo)[2] / 2) / max((hi - lo)[2], 1e-9))[:, None]
        col = ((1 - t) * [59, 82, 139] + t * [253, 231, 37]).clip(0, 255).astype("u1")
    out.mkdir(parents=True, exist_ok=True)
    (out / "preview.bin").write_bytes(pos.tobytes() + col.tobytes())


def _las(ctx: Ctx) -> Outcome:
    notes: list[str] = []
    try:
        with laspy.open(ctx.src) as f:
            h = f.header
            dims = set(h.point_format.dimension_names)
            has_rgb = {"red", "green", "blue"} <= dims
            crs = None
            with pywarnings.catch_warnings():
                pywarnings.simplefilter("ignore")
                try:
                    parsed = h.parse_crs()
                    crs = parsed.to_wkt() if parsed else None
                except Exception:
                    notes.append("The file has a CRS record that could not be read.")
            w = Writer(ctx, h.point_count, has_rgb, True, True)
            shift = 0
            for i, pts in enumerate(f.chunk_iterator(CHUNK)):
                rgb = None
                if has_rgb:
                    raw = np.column_stack([pts.red, pts.green, pts.blue])
                    if i == 0:
                        # The standard asks for 16-bit colour, many files store 8-bit values.
                        shift = 8 if raw.max(initial=0) > 255 else 0
                    rgb = np.minimum(raw >> shift, 255).astype("u1")
                w.add(
                    np.column_stack([pts.x, pts.y, pts.z]),
                    rgb,
                    np.asarray(pts.classification, dtype="u1"),
                    np.asarray(pts.intensity, dtype="<u2"),
                )
            extra = {
                "las_version": str(h.version),
                "point_format": h.point_format.id,
                "scales": h.scales.tolist(),
                "created": h.creation_date.isoformat() if h.creation_date else None,
                "software": h.generating_software,
            }
    except ImportFailed:
        raise
    except (laspy.errors.LaspyException, ValueError, RuntimeError, OSError, EOFError) as e:
        raise ImportFailed(f"The LAS/LAZ file is damaged: {e}") from e
    meta, more = w.finish(extra)
    return Outcome(meta, crs, None, CAPS, notes + more)


register("las", "LAS", "pointcloud", (".las",))(_las)
register("laz", "LAZ", "pointcloud", (".laz",))(_las)
register("copc", "COPC", "pointcloud", (".laz",), "Read fully and re-tiled to 3D Tiles")(_las)


def _ply_vertices(ctx: Ctx) -> tuple[np.ndarray, Any, dict[str, Any]]:
    import trimesh

    try:
        with ctx.src.open("rb") as f:
            kw = trimesh.exchange.ply.load_ply(f, prefer_color="vertex")
    except Exception as e:
        raise ImportFailed(f"The PLY file is damaged: {e}") from e
    raw = kw.get("metadata", {}).get("_ply_raw", {}).get("vertex", {}).get("data")
    return np.asarray(kw["vertices"], dtype=np.float64), raw, kw


@register("ply", "PLY point cloud", "pointcloud", (".ply",))
def ply(ctx: Ctx) -> Outcome:
    xyz, _, kw = _ply_vertices(ctx)
    colors = kw.get("vertex_colors", kw.get("colors"))
    w = Writer(ctx, len(xyz), colors is not None, False, False)
    for i in range(0, len(xyz), CHUNK):
        rgb = None if colors is None else np.asarray(colors)[i : i + CHUNK, :3].astype("u1")
        w.add(xyz[i : i + CHUNK], rgb)
    meta, notes = w.finish({})
    return Outcome(meta, None, None, CAPS, notes)


def _save_splats(ctx: Ctx, s: Splats) -> Outcome:
    n = len(s)
    ok = np.isfinite(s.xyz).all(1) & np.isfinite(s.scale).all(1) & np.isfinite(s.rotation).all(1)
    if not ok.all():
        s = s.take(np.flatnonzero(ok))
    if not len(s):
        raise ImportFailed("The file contains no valid splats")
    notes = ["Splats are optimised for appearance. Do not use them for precise measurements."]
    if len(s) < n:
        notes.append(f"{n - len(s):,} splats were invalid and were left out.")
    np.savez(ctx.norm / "splats.npz", **{k: getattr(s, k) for k in FIELDS})
    rgb = ((0.5 + SH_C0 * s.color).clip(0, 1) * 255).astype("u1")
    # A few splats far away are normal. They must not decide what the camera looks at.
    lo, hi = np.quantile(s.xyz, [0.01, 0.99], axis=0)
    inner = np.flatnonzero(((s.xyz >= lo) & (s.xyz <= hi)).all(1))
    write_preview(ctx.render, s.xyz[inner], rgb[inner], len(inner), lo, hi)
    meta = {
        "splats": len(s),
        "harmonic_degree": s.degree,
        "bounds": [*lo.tolist(), *hi.tolist()],
        "bounds_cover": "98 % of the splats on each axis",
    }
    return Outcome(meta, None, None, ["splats"], notes)


@register("gsplat", "Gaussian splats (PLY)", "splat", (".ply",))
def gsplat(ctx: Ctx) -> Outcome:
    xyz, raw, _ = _ply_vertices(ctx)
    if raw is None:
        raise ImportFailed("The Gaussian PLY has no readable vertex attributes")

    def read(*names: str) -> np.ndarray:
        try:
            return np.column_stack([np.asarray(raw[x], "f4").ravel() for x in names])
        except (KeyError, ValueError) as e:
            raise ImportFailed(f"The Gaussian PLY lacks the attribute {e}") from e

    have = (
        {k for k in raw if k.startswith("f_rest_")}
        if isinstance(raw, dict)
        else {k for k in (raw.dtype.names or ()) if k.startswith("f_rest_")}
    )
    k = len(have) // 3
    if len(have) != 3 * k or k not in SH_COEFFICIENTS:
        raise ImportFailed("The spherical harmonics of the Gaussian PLY are incomplete")
    sh = np.zeros((len(xyz), k, 3), "f4")
    for c in range(3):  # stored per colour channel
        for i in range(k):
            sh[:, i, c] = read(f"f_rest_{c * k + i}")[:, 0]
    return _save_splats(
        ctx,
        Splats(
            xyz,
            read("f_dc_0", "f_dc_1", "f_dc_2"),
            1 / (1 + np.exp(-read("opacity")[:, 0].clip(-30, 30))),
            read("scale_0", "scale_1", "scale_2"),
            read("rot_1", "rot_2", "rot_3", "rot_0"),
            sh,
        ),
    )


@register("splat", "Gaussian splats (.splat)", "splat", (".splat",), "Colours without view effects")
def splat(ctx: Ctx) -> Outcome:
    size = ctx.src.stat().st_size
    if size % 32 or size // 32 > get_settings().max_points:
        raise ImportFailed("The .splat file is damaged or too large")
    d = np.fromfile(ctx.src, [("p", "<f4", 3), ("s", "<f4", 3), ("c", "u1", 4), ("r", "u1", 4)])
    if not (np.isfinite(d["s"]).all() and (d["s"] >= 0).all()):
        raise ImportFailed("The file does not contain Gaussian splats")
    return _save_splats(
        ctx,
        Splats(
            d["p"].astype("f8"),
            (d["c"][:, :3] / 255 - 0.5) / SH_C0,
            d["c"][:, 3] / 255,
            np.log(np.maximum(d["s"], 1e-9)),
            (d["r"][:, [1, 2, 3, 0]].astype("f4") - 128) / 128,
            np.zeros((len(d), 0, 3), "f4"),
        ),
    )


@register("spz", "Gaussian splats (SPZ)", "splat", (".spz",), "Versions 2 and 3")
def spz(ctx: Ctx) -> Outcome:
    try:
        s = decode_spz(ctx.src.read_bytes(), get_settings().max_points)
    except ValueError as e:
        raise ImportFailed(str(e)) from e
    return _save_splats(ctx, s)


def _e57_chunks(e57: Any) -> Iterator[tuple[np.ndarray, Any, Any]]:
    for i in range(e57.scan_count):
        d = e57.read_scan(i, colors=True, intensity=True, ignore_missing_fields=True)
        xyz = np.column_stack([d["cartesianX"], d["cartesianY"], d["cartesianZ"]])
        rgb = None
        if "colorRed" in d:
            rgb = np.column_stack([d["colorRed"], d["colorGreen"], d["colorBlue"]]).astype("u1")
        inten = d.get("intensity")
        if inten is not None:
            lo, hi = float(np.min(inten)), float(np.max(inten))
            inten = ((inten - lo) / max(hi - lo, 1e-9) * 65535).astype("<u2")
        yield xyz, rgb, inten


@register("e57", "E57", "pointcloud", (".e57",), "Scan poses are applied")
def e57(ctx: Ctx) -> Outcome:
    import pye57

    try:
        f = pye57.E57(str(ctx.src))
        headers = [f.get_header(i) for i in range(f.scan_count)]
        fields = {n for h in headers for n in h.point_fields}
        w = Writer(
            ctx,
            sum(h.point_count for h in headers),
            "colorRed" in fields,
            False,
            "intensity" in fields,
        )
        for xyz, rgb, inten in _e57_chunks(f):
            w.add(xyz, rgb, None, inten)
        f.close()
    except (ImportFailed, KeyError):
        raise
    except Exception as e:
        raise ImportFailed(f"The E57 file is damaged: {e}") from e
    meta, notes = w.finish({"scans": len(headers)})
    return Outcome(meta, None, None, CAPS, notes)
