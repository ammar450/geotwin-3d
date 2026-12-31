# GeoTwin 3D

An open-source workspace for 3D GIS and digital twins. Import point clouds, models, terrain and
vector data, register assets, inspect them, compare surveys over time and export reports. It runs on
your own machine and needs no paid service, GPU or internet connection after the first build.

![Central Dresden with LoD2 buildings, terrain and aerial photo](docs/screenshots/dresden-presentation.jpg)

*Data: © GeoSN, [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0). Map around it: © OpenStreetMap contributors. The
buildings are untextured models with the 20 cm aerial photo laid over them, so walls repeat the roof edge.*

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

- **Data**: 20 formats, including LAS/LAZ, E57, IFC, CityGML, glTF, GeoTIFF and GeoPackage, with
  resumable uploads. Files without a coordinate system are never guessed: you are asked.
- **Map**: linked 2D and 3D views, sections, timeline and before/after view.
- **Display**: nine modes from street map to photo mesh and Gaussian splats, three quality levels,
  a presentation view and pictures up to 3,840 pixels wide. Street maps of the demo area work offline.
- **Assets**: your own types and fields, relations, attachments, history and bulk edits.
- **Analysis**: 17 tools with units, parameters, limits and sources stored with each result.
- **Change**: signed cloud distances, cloud to mesh, terrain differences, cut and fill, alignment.
- **Inspection**: templates, defects in 3D, tasks, verification and PDF reports.
- **Assistant**: answers fixed kinds of questions from your records, with references.

[docs/FEATURES.md](docs/FEATURES.md) lists what is tested, partial or missing.

![Change between two surveys of a synthetic yard](docs/screenshots/change-detection.png)

*Synthetic data: red is higher than before, purple has no counterpart in the older survey.*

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
