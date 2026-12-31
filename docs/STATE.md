# State of the work

Updated 2026-12-31.

| Milestone | State |
|---|---|
| 1 Foundation, sign-in, deployment | done |
| 2 Ingestion and jobs | done |
| 3 Georeferencing, 2D and 3D | done |
| 4 Assets | done |
| 5 Analysis | done |
| 6 Inspection and maintenance | done |
| 7 Change over time | done |
| 8 More formats, plug-ins | formats done, see limits in FEATURES.md. Plug-ins not started |
| 9 GeoAI | assistant done. Vision models not started: no verified model, licence or test data |
| 10 Performance, security, documentation | done for one server |
| 11 High-resolution rendering: base maps, orthophoto, terrain mesh, photo mesh, splats, modes, quality | done, see limits in FEATURES.md |
| 12 Sharing: OGC API Features, access keys, account links, overview, video, KMZ | done, see limits in FEATURES.md |

## Next steps

1. Try the OGC connection in QGIS and ArcGIS themselves.
2. Continue with [ROADMAP.md](../ROADMAP.md).

## Open points in rendering

- Laying a photo over buildings more than doubles the first load (6 s to 16 s for 1,523 buildings). The
  time is spent in Cesium, not on the server.
- A browser tab crashed at least seven times during automated runs in Playwright's Chromium: under "Ultra" and
  "Balanced", just after opening a second project, and while photographing the splat project frame by frame.
  The cause is not known. It did not come back in 23 project changes, in 50 s of continuous splat motion
  (Chromium and Chrome), or in 40 splat frames photographed in Chrome.
- Splats reach only about 10 fps on integrated graphics.

## Not verified

- Google Photorealistic 3D: no key was available.
- Dedicated graphics cards and high-resolution (HiDPI) screens.
- Linux host. Everything ran on Windows 11 with Docker Desktop (WSL2).
- `docker-compose.prod.yml` behind a real TLS proxy. Only its configuration was checked.
- The assistant with a real language model.
- Several API servers, and use by many people at once.
