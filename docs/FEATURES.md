# Feature status

**Tested**: automated tests cover it. **Partial**: works with the limits stated. **Planned**: missing.

| Area | Status | Notes |
|---|---|---|
| Accounts, organizations, roles, restricted projects | Tested | No e-mail: no password reset or invitations by mail |
| Resumable upload, checksum, duplicate check, cancel, retry | Tested | |
| LAS, LAZ, COPC, PLY, E57 | Tested | COPC is read fully and tiled again |
| glTF, GLB, OBJ, PLY mesh, IFC, CityGML | Tested | CityGML and IFC without appearance textures |
| GeoJSON, Shapefile, GeoPackage, KML, CSV | Tested | KMZ is rejected: unzip it first |
| GeoTIFF and COG | Tested | |
| 3D Tiles import | Partial | Shown as they are. No analysis |
| Geotagged photos | Partial | Shown as points with preview. No photogrammetry |
| Gaussian splats | Partial | PLY only, drawn as coloured points, not as splats |
| Coordinate systems, control points, height correction | Tested | Geoid grids are not bundled |
| 2D, 3D, split view, camera link, timeline, before/after | Tested | |
| Clipping, sections, colouring, class filter, point size | Partial | Covered by manual checks and some browser tests |
| Terrain from an imported elevation model | Partial | No worldwide terrain offline |
| Undo and redo | Partial | Asset and layer edits only |
| Assets, types, relations, bulk edit, import, export | Tested | |
| Selecting parts of a model as assets | Tested | A registered part shows a marker only when selected |
| 17 analysis tools | Tested | Against shapes with known answers |
| Change detection, alignment, cut and fill | Tested | Against known translation, rotation and volume |
| Occlusion handling | Partial | Areas without data are reported, sight lines are not modelled |
| Inspections, defects, tasks, reports | Tested | |
| Assistant with fixed rules | Tested | English questions of known kinds |
| Assistant with a language model | Partial | Adapter tested with a local fake server, not with a real model |
| Image segmentation, object detection, cloud classification | Planned | No model is included |
| Predictive maintenance | Planned | Needs real failure history |
| S3 storage, OGC API Features, OpenTelemetry traces | Planned | Logs are JSON, metrics are in Prometheus format |
| GPU processing, OpenDroneMap, COLMAP, CloudCompare | Planned | Import their output files |

## Known limits

- The analysis reports differences in shape. It does not decide whether something is damaged.
- "Confidence" describes data overlap and alignment. It is not a statistical probability.
- Change analysis and import need the point cloud in the worker's memory in part. Very large clouds
  need more than the default 3 GB. See [PERFORMANCE.md](PERFORMANCE.md).
- The request limiter counts per API process. The gateway also limits sign-in attempts.
- One server only. Running several API servers has not been tried.
