"""Cuts a rectangle out of a LAS or LAZ file:  crop.py in.laz out.laz xmin ymin xmax ymax"""

import sys

import laspy

src, dst, *box = sys.argv[1:]
x0, y0, x1, y1 = map(float, box)
with laspy.open(src) as r, laspy.open(dst, mode="w", header=r.header) as w:
    for p in r.chunk_iterator(1_000_000):
        w.write_points(p[(p.x >= x0) & (p.x < x1) & (p.y >= y0) & (p.y < y1)])
