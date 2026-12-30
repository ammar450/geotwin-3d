"""PDF reports. Every figure comes from stored records; nothing is generated text."""

import io
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Flowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

FONT = "Helvetica"
for _name, _file in (("DejaVu", "DejaVuSans.ttf"), ("DejaVu-Bold", "DejaVuSans-Bold.ttf")):
    for _dir in ("/usr/share/fonts/truetype/dejavu",):
        if (Path(_dir) / _file).exists():
            pdfmetrics.registerFont(TTFont(_name, f"{_dir}/{_file}"))
            FONT = "DejaVu"
BOLD = "DejaVu-Bold" if FONT == "DejaVu" else "Helvetica-Bold"
INK, LINE = colors.HexColor("#1b2430"), colors.HexColor("#c9d1da")
_base = getSampleStyleSheet()
BODY = ParagraphStyle(
    "b", parent=_base["BodyText"], fontName=FONT, fontSize=9, leading=12.5, textColor=INK
)
SMALL = ParagraphStyle(
    "s", parent=BODY, fontSize=7.5, leading=10, textColor=colors.HexColor("#5a6675")
)
H1 = ParagraphStyle("h1", parent=BODY, fontName=BOLD, fontSize=17, leading=21, spaceAfter=3)
H2 = ParagraphStyle(
    "h2", parent=BODY, fontName=BOLD, fontSize=11, leading=14, spaceBefore=10, spaceAfter=4
)


def text(v: Any, style: ParagraphStyle = BODY) -> Paragraph:
    s = "–" if v is None or v == "" else str(v)
    return Paragraph(escape(s).replace("\n", "<br/>"), style)


def facts(rows: list[tuple[str, Any]]) -> Table:
    t = Table([[text(k, SMALL), text(v)] for k, v in rows], colWidths=[45 * mm, 125 * mm])
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return t


def grid(head: list[str], rows: list[list[Any]], widths: list[float]) -> Table:
    t = Table(
        [[text(h, SMALL) for h in head], *[[text(c) for c in r] for r in rows]],
        colWidths=[w * mm for w in widths],
        repeatRows=1,
    )
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
            ]
        )
    )
    return t


def photo(path: Path, caption: str) -> list[Flowable]:
    from PIL import Image as Pil
    from PIL import ImageOps

    try:
        with Pil.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1400, 1400))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            w, h = im.size
    except Exception:
        return [text(f"{caption} (image could not be read)", SMALL)]
    k = min(110 * mm / w, 80 * mm / h)
    buf.seek(0)
    return [KeepTogether([Spacer(1, 4), Image(buf, w * k, h * k), text(caption, SMALL)])]


def flatten(d: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for k, v in d.items():
        label = f"{prefix}{k}"
        if isinstance(v, dict):
            out += flatten(v, f"{label} · ")
        elif isinstance(v, float):
            out.append((label, f"{v:,.4g}" if abs(v) < 1000 else f"{v:,.1f}"))
        elif isinstance(v, list):
            if len(v) <= 6 and all(isinstance(x, (int, float)) for x in v):
                out.append((label, ", ".join(f"{x:.4g}" for x in v)))
        else:
            out.append((label, v))
    return out


def chart(series: dict[str, Any]) -> list[Flowable]:
    """Line, scatter or histogram drawn from the stored series."""
    from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String

    w, h, x0, y0 = 480.0, 170.0, 44.0, 26.0
    d = Drawing(w, h)
    palette = [colors.HexColor(c) for c in ("#2563a8", "#c2571a", "#3a7d44", "#7a4fa3")]
    if series["kind"] == "histogram":
        ex, cy = series["edges"], series["counts"]
        xs, ys = ex, [0, max(cy) or 1]
    else:
        xs = [x for s in series["lines"] for x in s["x"]]
        ys = [y for s in series["lines"] for y in s["y"] if y is not None]
    lo_x, hi_x, lo_y, hi_y = min(xs), max(xs), min(ys), max(ys)
    hi_x, hi_y = hi_x if hi_x > lo_x else lo_x + 1, hi_y if hi_y > lo_y else lo_y + 1
    fx = lambda v: x0 + (v - lo_x) / (hi_x - lo_x) * (w - x0 - 8)  # noqa: E731
    fy = lambda v: y0 + (v - lo_y) / (hi_y - lo_y) * (h - y0 - 14)  # noqa: E731
    for i in range(5):
        vy, vx = lo_y + (hi_y - lo_y) * i / 4, lo_x + (hi_x - lo_x) * i / 4
        d.add(Line(x0, fy(vy), w - 8, fy(vy), strokeColor=LINE, strokeWidth=0.4))
        d.add(
            String(x0 - 4, fy(vy) - 2.5, f"{vy:.4g}", fontSize=6.5, textAnchor="end", fontName=FONT)
        )
        d.add(
            String(fx(vx), y0 - 10, f"{vx:.4g}", fontSize=6.5, textAnchor="middle", fontName=FONT)
        )
    if series["kind"] == "histogram":
        for a, b, c in zip(ex[:-1], ex[1:], cy, strict=True):
            d.add(
                Rect(
                    fx(a),
                    y0,
                    max(fx(b) - fx(a) - 0.5, 0.3),
                    fy(c) - y0,
                    fillColor=palette[0],
                    strokeColor=None,
                )
            )
    else:
        for i, s in enumerate(series["lines"]):
            pts: list[float] = []
            step = max(1, len(s["x"]) // 1500)
            for x, y in list(zip(s["x"], s["y"], strict=True))[::step]:
                if series["kind"] == "scatter":
                    d.add(Rect(fx(x), fy(y), 0.8, 0.8, fillColor=palette[i % 4], strokeColor=None))
                elif y is None:
                    if len(pts) >= 4:
                        d.add(PolyLine(pts, strokeColor=palette[i % 4], strokeWidth=1))
                    pts = []
                else:
                    pts += [fx(x), fy(y)]
            if len(pts) >= 4:
                d.add(PolyLine(pts, strokeColor=palette[i % 4], strokeWidth=1))
    names = [] if series["kind"] == "histogram" else [s["name"] for s in series["lines"]]
    return [
        d,
        text(
            f"{series['x_label']} / {series['y_label']}"
            + (f" — {', '.join(names)}" if names else ""),
            SMALL,
        ),
    ]


def build(path: Path, title: str, subtitle: str, story: list[Flowable]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    def footer(c: Any, doc: Any) -> None:
        c.setFont(FONT, 7)
        c.setFillColor(colors.HexColor("#5a6675"))
        c.drawString(
            20 * mm,
            10 * mm,
            f"{title[:90]} · created {datetime.now(UTC):%Y-%m-%d %H:%M} UTC with GeoTwin 3D",
        )
        c.drawRightString(190 * mm, 10 * mm, f"Page {doc.page}")

    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
        author="GeoTwin 3D",
    )
    doc.build(
        [text(title, H1), text(subtitle, SMALL), Spacer(1, 6), *story],
        onFirstPage=footer,
        onLaterPages=footer,
    )


def inspection_story(data: dict[str, Any]) -> list[Flowable]:
    i, asset = data["inspection"], data["asset"]
    s: list[Flowable] = [
        text("Asset", H2),
        facts(
            [
                ("Code", asset.code),
                ("Name", asset.name),
                ("Type", data["type_name"]),
                ("Criticality", asset.criticality),
                ("Position (lon, lat, height)", data["position"]),
            ]
        ),
        text("Inspection", H2),
        facts(
            [
                ("Status", i.status),
                ("Date", i.inspected_on),
                ("Inspector", data["inspector"]),
                ("Survey", data["survey"]),
                ("Condition", i.condition),
                ("Notes", i.notes),
            ]
        ),
    ]
    if i.status != "approved":
        s.insert(0, text("DRAFT – this inspection has not been approved.", H2))
    if data["answers"]:
        s += [text("Checklist", H2), grid(["Item", "Result"], data["answers"], [90, 80])]
    s.append(text(f"Defects ({len(data['defects'])})", H2))
    for d in data["defects"]:
        s.append(
            facts(
                [
                    ("Defect", d["title"]),
                    ("Class / severity", f"{d['classification'] or '–'} / {d['severity']}"),
                    ("Status", d["status"]),
                    ("Dimensions", ", ".join(f"{k}: {v}" for k, v in d["dimensions"].items())),
                    ("Position", d["position"]),
                    ("Description", d["description"]),
                ]
            )
        )
        for p, name in d["photos"]:
            s += photo(p, name)
        s.append(Spacer(1, 6))
    if not data["defects"]:
        s.append(text("No defects were recorded."))
    if data["tasks"]:
        s += [
            text("Maintenance tasks", H2),
            grid(
                ["Task", "Priority", "Due", "Status", "Resolution"],
                data["tasks"],
                [50, 20, 24, 24, 52],
            ),
        ]
    for p, name in data["photos"]:
        s += photo(p, name)
    return s


def analysis_story(r: Any) -> list[Flowable]:
    p = r.payload
    s: list[Flowable] = [
        text("Results", H2),
        facts(
            [
                *flatten(p["values"]),
                ("Units", ", ".join(f"{k}: {v}" for k, v in p["units"].items())),
            ]
        ),
    ]
    if p.get("series"):
        s += [text("Chart", H2), *chart(p["series"])]
    if p["warnings"]:
        s += [text("Limitations", H2), *[text(f"• {w}") for w in p["warnings"]]]
    prov = p["provenance"]
    params = {k: v for k, v in r.params.items() if not isinstance(v, dict) and v is not None}
    s += [text("Parameters", H2), facts(flatten(params) or [("Parameters", "defaults")])]
    crs = prov.get("engineering_crs")
    s += [
        text("Provenance", H2),
        facts(
            [
                ("Tool", prov["tool"]),
                ("Software", prov["software"]),
                ("Engineering CRS", crs and f"{crs['name']} (EPSG:{crs['epsg']})"),
            ]
        ),
    ]
    for x in prov["inputs"]:
        s += [
            Spacer(1, 4),
            facts(
                [
                    ("Dataset", f"{x['dataset_id']} v{x['version']}"),
                    ("SHA-256", x["sha256"]),
                    ("CRS", x["crs"] and f"{x['crs']['name']} (source: {x['crs_origin']})"),
                    ("Vertical datum", x["vertical_datum"]),
                    ("Height correction", f"{x['vertical_offset_m']} m"),
                ]
            ),
        ]
    return s


def inventory_story(assets: list[Any], types: dict[Any, str]) -> list[Flowable]:
    today = date.today()
    late = sum(1 for a in assets if a.next_inspection_on and a.next_inspection_on < today)
    counts: dict[str, int] = {}
    for a in assets:
        counts[a.condition] = counts.get(a.condition, 0) + 1
    return [
        facts(
            [
                ("Assets", len(assets)),
                ("Overdue inspections", late),
                *[(f"Condition: {k}", v) for k, v in sorted(counts.items())],
            ]
        ),
        text("Assets", H2),
        grid(
            ["Code", "Name", "Type", "Condition", "Criticality", "Next inspection"],
            [
                [
                    a.code,
                    a.name,
                    types.get(a.type_id),
                    a.condition,
                    a.criticality,
                    a.next_inspection_on,
                ]
                for a in assets
            ],
            [30, 48, 30, 20, 20, 22],
        ),
    ]
