"""Creates a demonstration project through the public API.

    python datasets/make_synthetic.py            (yard)
    python datasets/fetch.py get --demo dresden  (dresden, bridge, change, photomesh or splats)
    python datasets/load_demo.py dresden --email you@example.org

The account is created if it does not exist. The password is asked for, or read from the
environment variable GEOTWIN_PASSWORD. Inspections, defects and tasks that this script adds
are invented, and say so in their text.
"""

import argparse
import getpass
import json
import os
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import yaml

HERE = Path(__file__).resolve().parent
SYNTHETIC = "SYNTHETIC EXAMPLE, invented for demonstration. "


class Api:
    def __init__(self, url, email, password):
        self.c = httpx.Client(base_url=url + "/api", headers={"X-GeoTwin": "1"}, timeout=120)
        r = self.c.post("/auth/login", json={"email": email, "password": password})
        if r.status_code == 401:
            r = self.c.post("/auth/register", json={
                "email": email, "password": password, "name": "Demo user",
                "organization": "Demonstrations"})
        if r.is_error:
            sys.exit(f"Sign-in failed: {r.text}")
        self.org = self.c.get("/auth/me").json()["organizations"][0]["id"]
        self.p = ""

    def __call__(self, path, body=None, method=None, base=None):
        url = (self.p if base is None else base) + path
        r = self.c.request(method or ("POST" if body is not None else "GET"), url, json=body)
        if r.is_error:
            sys.exit(f"{url}: {r.status_code} {r.text}")
        return r.json() if r.content else None

    def project(self, name, description, epsg, datum):
        body = {"org_id": self.org, "name": name, "description": description,
                "metric_epsg": epsg, "vertical_datum": datum}
        p = self("/projects", body, base="")
        self.p = f"/projects/{p['id']}"
        return p["id"]

    def upload(self, path, name, **meta):
        size = path.stat().st_size
        s = self("/uploads", {"filename": path.name, "size_bytes": size})
        at, step = 0, s["chunk_bytes"]
        with path.open("rb") as f:
            while b := f.read(step):
                r = self.c.put(f"{self.p}/uploads/{s['id']}", params={"offset": at}, content=b)
                r.raise_for_status()
                at += len(b)
        d = self(f"/uploads/{s['id']}/complete", {"name": name, **meta})
        return self.ready(d["id"], name)

    def ready(self, did, name):
        start = time.time()
        while True:
            d = self(f"/datasets/{did}")
            if d["status"] not in ("pending", "processing"):
                break
            time.sleep(1)
        print(f"  {name}: {d['status']} after {time.time() - start:.0f} s {d['error'] or ''}")
        for w in d["meta"].get("warnings", []):
            print(f"    note: {w}")
        return d

    def run(self, tool, **params):
        r = self(f"/analysis/{tool}", {"params": params})
        if "result" in r:
            return r["result"]
        while (j := self(f"/jobs/{r['job']['id']}"))["status"] in ("queued", "running"):
            time.sleep(1)
        if j["status"] != "succeeded":
            sys.exit(f"{tool}: {j['error']}")
        return self(f"/results/{j['result_id']}")


def source(key):
    e = yaml.safe_load((HERE / "registry.yaml").read_text(encoding="utf-8"))["datasets"][key]
    folder = HERE / "downloads" / key
    if not folder.exists():
        sys.exit(f"Run first: python datasets/fetch.py get {key}")
    return folder, {"license": e["license"], "attribution": e["attribution"]}


def inspect(api, asset, title, fields, answers, condition, defects):
    t = api("/inspection-templates", {
        "name": f"{title} template", "interval_days": 365, "fields": fields,
        "defect_classes": sorted({d["classification"] for d in defects})})
    i = api("/inspections", {"asset_id": asset["id"], "title": title, "template_id": t["id"],
                             "notes": SYNTHETIC})
    u = f"/inspections/{i['id']}"
    api(u, {"status": "in_progress"}, "PATCH")
    made = [api("/defects", {"asset_id": asset["id"], "inspection_id": i["id"],
                             "description": SYNTHETIC, "geometry": asset["geometry"], **d})
            for d in defects]
    api(u, {"status": "completed", "condition": condition, "answers": answers}, "PATCH")
    api(u, {"status": "approved"}, "PATCH")
    for d in made:
        api("/tasks", {"asset_id": asset["id"], "defect_id": d["id"], "priority": d["severity"],
                       "title": f"Repair: {d['title']}", "description": SYNTHETIC,
                       "due_on": (date.today() + timedelta(days=30)).isoformat()})
    api("/reports", {"kind": "inspection", "entity_id": i["id"]})


def dresden(api):
    pid = api.project("Dresden city centre",
                      "Official terrain and LoD2 buildings of GeoSN. Inspection data is synthetic.",
                      25833, "DHHN2016 (NHN)")
    folder, credit = source("dresden-dgm1")
    api.upload(next(folder.glob("*.tif")), "Terrain DGM1", **credit)
    folder, credit = source("dresden-dom1")
    dom = api.upload(next(folder.glob("*.tif")), "Surface model DOM1", **credit)
    layer = next(x for x in api("/layers") if x["dataset_id"] == dom["id"])
    # For analysis. As ground it would bury the buildings.
    api(f"/layers/{layer['id']}", {"visible": False, "style": {"surface_model": True}}, "PATCH")
    folder, credit = source("dresden-dop20")
    api.upload(next(folder.glob("*.tif")), "Orthophoto DOP20, 19 March 2024", **credit)
    api("/basemaps", {
        "name": "GeoSN aerial photo, 20 cm (online)", "type": "wms", "group": "aerial",
        "url": "https://geodienste.sachsen.de/wms_geosn_dop-rgb/guest", "layer": "sn_dop_020",
        "attribution": "© GeoSN, dl-de/by-2-0", "max_zoom": 19,
        "bounds": [11.8, 50.1, 15.1, 51.7]})
    folder, credit = source("dresden-lod2")
    d = api.upload(next(folder.glob("*.gml")), "Buildings LoD2", **credit)
    layer = next(x for x in api("/layers") if x["dataset_id"] == d["id"])
    api(f"/layers/{layer['id']}", {"style": {"drape": True}}, "PATCH")
    n = api(f"/datasets/{d['id']}/register-assets", {"code_prefix": "DD-"})["created"]
    print(f"  {n} buildings registered as assets")
    a = api("/assets?limit=1&sort=code")["items"][0]
    inspect(api, api(f"/assets/{a['id']}"), "Roof check",
            [{"key": "access", "label": "Roof accessible", "type": "boolean", "required": True}],
            {"access": True}, "fair",
            [{"title": "Loose tiles", "classification": "roofing", "severity": "medium"}])
    return pid


def place(api, d, crs, at, turn=((1, 0, 0), (0, 1, 0), (0, 0, 1)), **more):
    """Puts a model without coordinates at a position given in metres of `crs`."""
    m = [[*turn[i], at[i]] for i in range(3)] + [[0, 0, 0, 1]]
    api(f"/datasets/{d['id']}/georeference", {"crs": crs, "transform": m, "method": "manual", **more})
    return api.ready(d["id"], "  placed")


def photomesh(api):
    """Real photo textures. The author publishes the position, but neither direction nor scale."""
    from pyproj import Transformer

    pid = api.project("Photo mesh: bunker LO36",
                      "Mesh from photos, at the position its author published (50.65258 N, "
                      "14.02502 E). Its direction, height and scale are not documented, so do not "
                      "measure in it.", 25833, "unknown")
    folder, credit = source("photomesh-bunker")
    d = api.upload(folder / "bunker-lo36.glb", "Bunker LO36, photo mesh", **credit)
    e, n = Transformer.from_crs(4326, 25833, always_xy=True).transform(14.0250173, 50.6525751)
    low = d["meta"]["bounds"][2]
    place(api, d, "25833", (e, n, -low))
    return pid


def splats(api):
    pid = api.project("Gaussian splats: building facade",
                      "Splats and their reference point cloud share one system in metres. The real "
                      "place is not published: the position on the map is ARBITRARY.", 32632, "unknown")
    folder, credit = source("splats-facade")
    for pattern, name in (("*.ply", "Facade, Gaussian splats"), ("*.e57", "Facade, reference points")):
        d = api.upload(next(folder.rglob(pattern)), name, **credit)
        place(api, d, "32632", (500000, 5000000, 8),
              turn=((0, -1, 0), (0, 0, -1), (1, 0, 0)))  # the file's X axis points up
    return pid


def bridge(api):
    pid = api.project("Bridge inspection",
                      "Design model by buildingSMART at an arbitrary location. It is not a real "
                      "bridge, and all inspection data is synthetic.", 25833, "none, invented")
    folder, credit = source("bridge-ifc")
    d = api.upload(folder / "Infra-Bridge.ifc", "Bridge model", **credit)
    if d["status"] == "needs_crs":
        # The file has local coordinates only. The place is chosen freely, not surveyed.
        m = [[1, 0, 0, 411000], [0, 1, 0, 5655000], [0, 0, 1, 0], [0, 0, 0, 1]]
        api(f"/datasets/{d['id']}/georeference",
            {"crs": "25833", "transform": m, "vertical_offset_m": 110, "method": "manual"})
        d = api.ready(d["id"], "Bridge model, placed")
    n = api(f"/datasets/{d['id']}/register-assets", {"code_prefix": "BR-"})["created"]
    print(f"  {n} components registered as assets")
    a = api("/assets?limit=1&sort=code")["items"][0]
    inspect(api, api(f"/assets/{a['id']}"), "Main inspection",
            [{"key": "spalling", "label": "Spalling", "type": "choice",
              "options": ["none", "local", "widespread"], "required": True}],
            {"spalling": "local"}, "poor",
            [{"title": "Crack with efflorescence", "classification": "crack", "severity": "high",
              "dimensions": {"length_mm": 640, "width_mm": 0.4}},
             {"title": "Concrete spalling", "classification": "spalling", "severity": "medium",
              "dimensions": {"length_mm": 120, "width_mm": 90, "depth_mm": 15}}])
    return pid


def change(api):
    pid = api.project("Delft, AHN3 to AHN5",
                      "Two national laser scans of the same place, cut to a small window.",
                      28992, "NAP")
    ids = []
    for key, name, when in (("ahn3-delft", "AHN3", "2014-03-01"), ("ahn5-delft", "AHN5", "2023-03-01")):
        folder, credit = source(key)
        s = api("/surveys", {"name": name, "captured_on": when, "method": "Airborne laser scanning",
                             "accuracy_m": 0.05,
                             "notes": "Day and month are placeholders; see the publisher for flight "
                                      "dates. The accuracy is the publisher's nominal height noise."})
        cut = folder / f"{key}-window.laz"
        if not cut.exists():
            subprocess.run([sys.executable, HERE / "crop.py", next(folder.glob("*25.laz")), cut,
                            *map(str, WINDOW)], check=True)
        ids.append(api.upload(cut, name, survey_id=s["id"], **credit)["id"])
    r = api.run("cloud_change", before_id=ids[0], after_id=ids[1])
    print(json.dumps({k: v for k, v in r["values"].items() if not isinstance(v, dict)}, indent=1))
    api("/reports", {"kind": "analysis", "entity_id": r["id"]})
    return pid


def yard(api):
    g = HERE / "generated"
    pid = api.project("Synthetic yard", "Invented scene with exactly known changes.", 25833, "none, invented")
    ids = {}
    for epoch, when in (("before", "2024-04-01"), ("after", "2024-10-01")):
        s = api("/surveys", {"name": f"Survey {epoch}", "captured_on": when, "accuracy_m": 0.015})
        for part, suffix in (("cloud", ".laz"), ("dtm", "-dtm.tif")):
            f = g / f"yard-{epoch}{suffix}"
            ids[part, epoch] = api.upload(f, f"Yard {epoch} {part}", survey_id=s["id"], synthetic=True)["id"]
    api.run("cloud_change", before_id=ids["cloud", "before"], after_id=ids["cloud", "after"])
    r = api.run("cut_fill", before_id=ids["dtm", "before"], after_id=ids["dtm", "after"])
    truth = json.loads((g / "truth.json").read_text())["stockpile_growth_m3"]
    print(f"  stockpile growth: measured {r['values']['fill_m3']:.1f} m3, true {truth:.1f} m3")
    return pid


# RD New metres. The 250 m window of the tile with the most changed ground and buildings.
WINDOW = (89770, 443730, 90020, 443980)

if __name__ == "__main__":
    demos = {f.__name__: f for f in (dresden, bridge, change, yard, photomesh, splats)}
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    a.add_argument("demo", choices=demos)
    a.add_argument("--email", required=True)
    a.add_argument("--url", default="http://localhost:3080")
    a = a.parse_args()
    password = os.environ.get("GEOTWIN_PASSWORD") or getpass.getpass("Password: ")
    client = Api(a.url, a.email, password)
    print(f"Project: {a.url}/p/{demos[a.demo](client)}")
