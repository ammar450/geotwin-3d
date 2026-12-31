# Third-party software and data

Exact versions are in `apps/api/requirements.lock` and `apps/web/package-lock.json`. Main parts:

| Component | Licence |
|---|---|
| CesiumJS | Apache-2.0 |
| MapLibre GL JS, Three.js, React, Next.js | BSD-3-Clause, MIT |
| FastAPI, SQLAlchemy, Pydantic, Celery | MIT, BSD-3-Clause |
| GDAL through Rasterio and Pyogrio, PROJ through pyproj | MIT, BSD-3-Clause |
| pmtiles, @protomaps/basemaps, @mapbox/vector-tile, pbf | BSD-3-Clause |
| fast-simplification | MIT |
| Noto Sans map fonts | OFL-1.1 |
| NumPy, SciPy, Shapely, GeoPandas, laspy | BSD |
| small_gicp, trimesh, pye57, lazrs | MIT |
| ReportLab | BSD |
| **IfcOpenShell** | **LGPL-3.0-or-later** |
| **psycopg** | **LGPL-3.0-only** |
| **sharp-libvips** (installed by Next.js) | **LGPL-3.0-or-later** |
| certifi | MPL-2.0 |

The LGPL parts are used as separate, unmodified libraries that can be replaced. Check the terms
before you distribute images. PostGIS (GPL-2.0-or-later), PostgreSQL, Valkey and nginx run as
separate programs in their own containers.

Natural Earth map data is in the public domain. The bundled street map is © OpenStreetMap
contributors, ODbL. Demo data is credited in [DATASETS.md](DATASETS.md).
