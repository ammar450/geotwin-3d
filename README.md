# GeoTwin 3D

[![CI](https://github.com/ammar450/geotwin-3d/actions/workflows/ci.yml/badge.svg)](https://github.com/ammar450/geotwin-3d/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)

An open-source workspace for 3D GIS and digital twins. Import point clouds, models, terrain and
vector data, register assets, inspect them, compare surveys over time and export reports. It runs on
your own machine and needs no paid service, GPU or internet connection after the first build.

![Central Dresden with LoD2 buildings, terrain and aerial photo](docs/media/dresden.jpg)

*Data: © GeoSN, [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0). Map around it: © OpenStreetMap contributors. The
buildings are untextured models with the 20 cm aerial photo laid over them, so walls repeat the roof edge.*

**[Watch the walkthrough](docs/media/demo.mp4)** (1:39, no sound). Its flyovers were rendered frame by frame, so
they look smoother than live use, and loading time was cut.

## What it is useful for

Survey data often ends up in separate tools: one for point clouds, one for GIS layers, one for BIM, and
spreadsheets for inspections. GeoTwin 3D keeps them in one georeferenced scene.

- **Inspect infrastructure**: open a bridge or building, mark a defect at its position in 3D, create the repair
  task and hand over a PDF report.
- **Follow a site over time**: compare two laser scans or terrain models and get the changed areas and volumes.
- **Keep an asset inventory**: turn the buildings of a city model into records with your own fields and history.
- **Show a project**: present terrain, aerial photos, photo meshes and Gaussian splats in the browser.

It reports differences in shape. It does not decide whether something is damaged.

## Start

You need Docker with Compose and about 4 GB of free memory.

```sh
docker compose up --build
```

Open <http://localhost:3080>, create an account and a project, then import a file. On Windows, use
Docker Desktop with WSL2.

A new organization starts with a small example of Dresden. For the larger demos, install Python 3.12 and run:

```sh
pip install httpx pyyaml numpy laspy[lazrs] rasterio pyproj
python datasets/fetch.py get --demo dresden
python datasets/load_demo.py dresden --email you@example.org
```

`photomesh`, `splats`, `bridge`, `change` and `yard` are further demos. See [DATASETS.md](DATASETS.md).

## What it does

- **Data**: 21 formats, including LAS/LAZ, E57, IFC, CityGML, glTF, GeoTIFF, GeoPackage and KMZ, with
  resumable uploads. Files without a coordinate system are never guessed: you are asked.
- **Map**: linked 2D and 3D views, sections, timeline and before/after view.
- **Display**: nine modes from street map to photo mesh and Gaussian splats, three quality levels,
  a presentation view, video recording and pictures up to 3,840 pixels wide. Street maps of the demo area work offline.
- **Assets**: your own types and fields, relations, attachments, history and bulk edits.
- **Analysis**: 17 tools with units, parameters, limits and sources stored with each result.
- **Change**: signed cloud distances, cloud to mesh, terrain differences, cut and fill, alignment.
- **Inspection**: templates, defects in 3D, tasks, verification and PDF reports.
- **Overview**: condition, open defects and overdue work of a project at a glance.
- **Connections**: read-only OGC API Features with access keys, for QGIS, ArcGIS and scripts.
- **Assistant**: answers fixed kinds of questions from your records, with references.

[docs/FEATURES.md](docs/FEATURES.md) lists what is tested, partial or missing.

## Pictures

| | |
|---|---|
| ![Photo mesh of a bunker](docs/media/photo-mesh.jpg) | ![Building facade as Gaussian splats](docs/media/splats.jpg) |
| Photo mesh, 743,000 triangles. Bunker LO36 by matousekfoto, CC BY 4.0 | 642,575 Gaussian splats. GSPB 07 by Luigi Barazzetti, Politecnico di Milano, CC BY 4.0 |
| ![Change between two laser scans](docs/media/change.jpg) | ![Asset record of a building](docs/media/asset-record.jpg) |
| AHN3 to AHN5 near Delft: red is higher, purple has no counterpart. Data: AHN, GeoTiles.nl / TU Delft, CC BY 4.0 | Building record. The inspection is synthetic. Data: © GeoSN, dl-de/by-2-0; © OpenStreetMap contributors |

## Documentation

| | |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Parts, data flow, database, decisions |
| [docs/FEATURES.md](docs/FEATURES.md) | Status of every feature, and known limits |
| [DATASETS.md](DATASETS.md) | Public data, licences, demos |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Production, backup, restore, troubleshooting |
| [docs/TESTING.md](docs/TESTING.md) | Tests and numerical accuracy |
| [docs/PERFORMANCE.md](docs/PERFORMANCE.md) | Measurements |
| [docs/API.md](docs/API.md) | HTTP API |
| [SECURITY.md](SECURITY.md) | Protections and how to report a problem |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, new formats and tools |
| [ROADMAP.md](ROADMAP.md) | What comes next |

Apache License 2.0. Dependencies are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
