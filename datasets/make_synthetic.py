"""Writes the synthetic yard used by the demo project, the end-to-end tests and the benchmarks.

All files are invented. The scene has a stockpile, a building and trees, surveyed twice.
Between the surveys the stockpile grows, a container is removed and a new one appears, so
the true changes are known exactly. They are written to truth.json.

    python datasets/make_synthetic.py [output folder] [--points 300000]
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api/tests"))
import geotwin  # noqa: E402, F401  (clears PROJ settings of other programs)
import samples as S  # noqa: E402

SIZE = 120.0
PILE = (85.0, 40.0)
SLOPE = 0.02
CONTAINERS = {"before": [(20.0, 80.0)], "after": [(20.0, 95.0)]}
CONE = {"before": (4.0, 14.0), "after": (6.0, 18.0)}  # height and radius in metres
BOX = (12.0, 2.5, 2.6)


def ground(x, y, epoch):
    h, r = CONE[epoch]
    d = np.hypot(x - PILE[0], y - PILE[1])
    return 110 + SLOPE * x + np.maximum(0, h * (1 - d / r))


def box(rng, n, x, y, z, sx, sy, sz):
    """Points on the roof and the four walls."""
    area = np.array([sx * sy, sx * sz, sx * sz, sy * sz, sy * sz])
    face = rng.choice(5, n, p=area / area.sum())
    u, v = rng.uniform(size=(2, n))
    p = np.empty((n, 3))
    p[:] = np.column_stack([u * sx, v * sy, np.full(n, sz)])
    for k, at in ((1, 0.0), (2, sy)):
        m = face == k
        p[m] = np.column_stack([u[m] * sx, np.full(m.sum(), at), v[m] * sz])
    for k, at in ((3, 0.0), (4, sx)):
        m = face == k
        p[m] = np.column_stack([np.full(m.sum(), at), u[m] * sy, v[m] * sz])
    return p + [x, y, z]


def survey(epoch, n, seed, noise=0.015):
    r = np.random.default_rng(seed)
    xy = r.uniform(0, SIZE, (int(n * 0.7), 2))
    under = np.zeros(len(xy), bool)
    parts, classes, colours = [], [], []

    def add(p, cls, rgb):
        parts.append(p)
        classes.append(np.full(len(p), cls, "u1"))
        colours.append(np.clip(np.array(rgb) + r.normal(0, 9, (len(p), 1)), 0, 255))

    solids = [(35.0, 15.0, 20.0, 12.0, 8.0, 6, (188, 120, 96))]
    solids += [(x, y, *BOX, 1, (60, 110, 160)) for x, y in CONTAINERS[epoch]]
    for x, y, sx, sy, sz, cls, rgb in solids:
        under |= (xy[:, 0] > x) & (xy[:, 0] < x + sx) & (xy[:, 1] > y) & (xy[:, 1] < y + sy)
        k = int(n / SIZE**2 * (sx * sy + 2 * sz * (sx + sy)))
        add(box(r, k, x, y, 110 + SLOPE * x, sx, sy, sz), cls, rgb)
    xy = xy[~under]
    z = ground(*xy.T, epoch)
    pile = np.hypot(xy[:, 0] - PILE[0], xy[:, 1] - PILE[1]) < CONE[epoch][1]
    add(np.column_stack([xy, z])[~pile], 2, (128, 134, 118))
    add(np.column_stack([xy, z])[pile], 2, (176, 150, 104))
    for x, y in ((100, 95), (108, 88), (96, 104), (70, 100)):
        d = r.normal(size=(int(n * 0.02), 3))
        d *= 3 * r.uniform(size=(len(d), 1)) ** (1 / 3) / np.linalg.norm(d, axis=1)[:, None]
        add(d + [x, y, 117], 5, (74, 118, 62))
    xyz = np.vstack(parts)
    xyz += r.normal(0, noise, xyz.shape)
    rgb = (np.vstack(colours) * 257).astype("u2")
    return S.las(xyz + [S.E0, S.N0, 0], cls=np.concatenate(classes), rgb=rgb, laz=True)


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("out", nargs="?", default="datasets/generated")
    a.add_argument("--points", type=int, default=300_000)
    a = a.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for seed, epoch in enumerate(("before", "after")):
        (out / f"yard-{epoch}.laz").write_bytes(survey(epoch, a.points, seed))
        (out / f"yard-{epoch}-dtm.tif").write_bytes(
            S.dem(lambda x, y, e=epoch: ground(x, y, e), size=int(SIZE), cell=0.5)
        )
    (out / "house.ifc").write_bytes(S.ifc())
    rows = ["code,name,lon,lat,height,condition,next_inspection_on"]
    for code, name, e, n, h, cond, due in (
        ("PILE-1", "Gravel stockpile", *PILE, 116, "good", "2099-01-01"),
        ("BLD-1", "Workshop", 45, 21, 119, "fair", "2024-03-01"),
        ("GATE-1", "Main gate", 2, 60, 111, "poor", ""),
    ):
        lon, lat, _ = S.lonlat((e, n))[0]
        rows.append(f"{code},{name},{lon:.9f},{lat:.9f},{h},{cond},{due}")
    (out / "assets.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    vol = {k: float(np.pi * r**2 * h / 3) for k, (h, r) in CONE.items()}
    truth = {
        "note": "Synthetic scene. These numbers follow from its construction.",
        "crs": "EPSG:25833",
        "origin": [S.E0, S.N0],
        "stockpile_volume_m3": vol,
        "stockpile_growth_m3": vol["after"] - vol["before"],
        "container_size_m": BOX,
        "containers": CONTAINERS,
        "noise_m": 0.015,
    }
    (out / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
