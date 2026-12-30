"""Measures the running deployment with synthetic point clouds of three sizes.

    python datasets/benchmark.py --email you@example.org --out docs/benchmark.json

Creates one project per size. The worker restarts before each size, so that the peak memory the
kernel reports belongs to that size only. Browser figures come from apps/web/scripts/measure.mjs.
"""

import argparse
import getpass
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from load_demo import HERE, Api

# cgroup v2, then v1. The kernel counts file cache too, so this is an upper bound.
PEAK = "cat /sys/fs/cgroup/memory.peak 2>/dev/null || cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes"
SIZES = {"small": 250_000, "medium": 2_000_000, "large": 10_000_000}


def compose(*args):
    env = os.environ | {"MSYS_NO_PATHCONV": "1"}
    r = subprocess.run(["docker", "compose", *args], capture_output=True, text=True, env=env,
                       cwd=HERE.parent, check=True)
    return r.stdout.strip()


def seconds(job):
    a, b = (datetime.fromisoformat(job[k]) for k in ("started_at", "finished_at"))
    return round((b - a).total_seconds(), 2)


def latency(api, path, n=60):
    ms = []
    for _ in range(n):
        t = time.perf_counter()
        r = api.c.get(api.p + path)
        ms.append((time.perf_counter() - t) * 1000)
        r.raise_for_status()
    ms.sort()
    return {"median_ms": round(statistics.median(ms), 1), "p95_ms": round(ms[int(n * 0.95)], 1)}


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    a.add_argument("--email", required=True)
    a.add_argument("--url", default="http://localhost:3080")
    a.add_argument("--sizes", default="small,medium,large")
    a.add_argument("--out", type=Path)
    a = a.parse_args()
    api = Api(a.url, a.email, os.environ.get("GEOTWIN_PASSWORD") or getpass.getpass())
    out = {"date": time.strftime("%Y-%m-%d"), "client": platform.platform(), "sizes": {}}
    for size in a.sizes.split(","):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, HERE / "make_synthetic.py", tmp, "--points",
                            str(SIZES[size])], check=True, stdout=subprocess.DEVNULL)
            compose("restart", "worker")
            pid = api.project(f"Benchmark {size}", "Synthetic.", 25833, "none, invented")
            ids, row = [], {"project": pid}
            for epoch in ("before", "after"):
                f = Path(tmp) / f"yard-{epoch}.laz"
                t = time.perf_counter()
                d = api.upload(f, epoch, synthetic=True)
                ids.append(d["id"])
                if epoch == "before":
                    row |= {"points": d["meta"]["points"], "file_mb": round(f.stat().st_size / 1e6, 1),
                            "upload_and_import_s": round(time.perf_counter() - t, 1)}
        jobs = api("/jobs")
        jobs = jobs.get("items", jobs) if isinstance(jobs, dict) else jobs
        row["import_s"] = seconds(next(j for j in jobs if j["kind"] == "import"))
        r = api.run("cloud_change", before_id=ids[0], after_id=ids[1])
        row["points_compared"] = r["values"]["points_ref"]  # large clouds are sampled
        jobs = api("/jobs")
        jobs = jobs.get("items", jobs) if isinstance(jobs, dict) else jobs
        row["change_s"] = seconds(next(j for j in jobs if j["kind"] == "analysis:cloud_change"))
        row["worker_peak_mb"] = round(int(compose("exec", "-T", "worker", "sh", "-c", PEAK)) / 1e6)
        row["api"] = {"datasets": latency(api, "/datasets"), "assets": latency(api, "/assets?limit=50")}
        out["sizes"][size] = row
        print(size, json.dumps(row), flush=True)
    if a.out:
        a.out.write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
