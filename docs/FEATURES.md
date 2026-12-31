# Feature status

**Tested**: automated tests cover it. **Partial**: works with the limits stated. **Planned**: missing.

| Area | Status | Notes |
|---|---|---|
| Accounts, organizations, roles, restricted projects | Tested | No e-mail is sent: an administrator hands over invitation and new-password links |
| Resumable upload, checksum, duplicate check, cancel, retry | Tested | |
| LAS, LAZ, COPC, PLY, E57 | Tested | COPC is read fully and tiled again |
| glTF, GLB, OBJ, PLY mesh, IFC, CityGML | Tested | CityGML and IFC without appearance textures |
| GeoJSON, Shapefile, GeoPackage, KML, KMZ, CSV | Tested | Pictures and models inside a KMZ are not imported |
| GeoTIFF and COG | Tested | |
| 3D Tiles import | Partial | Shown as they are. No analysis |
| Geotagged photos | Partial | Shown as points with preview. No photogrammetry |
| Gaussian splats: PLY, SPLAT, SPZ | Partial | Drawn as real splats with levels of detail. For viewing only: no measuring, opacity or clipping |
| Textured meshes: OBJ, glTF, GLB | Tested | Photo textures, UV and material kept, up to 5 levels of detail in the demo. No KTX2 textures |
| Base maps: offline PMTiles, OpenStreetMap, Sentinel-2, own XYZ, TMS, WMS, WMTS | Tested | WMTS as a tile address. Only hosts the operator allows. The offline street map has no labels in 3D |
| Orthophotos at source resolution | Tested | Sent as JPEG 92 for display. The stored file keeps every pixel |
| Aerial photo laid over untextured models | Partial | Seen from above only: walls repeat the roof edge. Slows the first view |
| Nine display modes, three quality levels, presentation view, picture and video export | Tested | Video runs at the speed the computer draws, up to 2 minutes, at most 1920×1080. Off with Google tiles and Cesium ion imagery |
| Cesium ion satellite imagery | Partial | Off by default, 3D only. Checked by hand with a real token on 2026-12-31 |
| Google Photorealistic 3D | Partial | Off by default. Written from the documentation, **never tried with a real key** |
| Coordinate systems, control points, height correction | Tested | Geoid grids are not bundled |
| 2D, 3D, split view, camera link, timeline, before/after | Tested | |
| Clipping, sections, colouring, class filter, point size | Partial | Covered by manual checks and some browser tests |
| Terrain from an imported elevation model | Tested | Quantized mesh with normals. No worldwide terrain: import a file such as Copernicus GLO-30, which includes roofs and trees |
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
| Project overview: condition, open defects, overdue work | Tested | Current state only, no history |
| OGC API Features for QGIS, ArcGIS and scripts, with access keys | Tested | Read-only, WGS 84 only. Heights are an attribute, not a coordinate. Tested over HTTP, not yet in QGIS or ArcGIS itself |
| S3 storage, OpenTelemetry traces | Planned | Logs are JSON, metrics are in Prometheus format |
| GPU processing, OpenDroneMap, COLMAP, CloudCompare | Planned | Import their output files |

## Known limits

- All 3D layers share the height reference of the project. Heights are not converted to the
  ellipsoid by themselves. For Google tiles, enter the geoid height by hand.
- Quality settings decide how much of the data is loaded. They cannot add detail it does not have.
- "Ultra" switches off contact shading and edge smoothing when a computer is too slow for them.
- HDR is left out on purpose, because it changes the colours of photos.

- The analysis reports differences in shape. It does not decide whether something is damaged.
- "Confidence" describes data overlap and alignment. It is not a statistical probability.
- Change analysis and import need the point cloud in the worker's memory in part. Very large clouds
  need more than the default 3 GB. See [PERFORMANCE.md](PERFORMANCE.md).
- The request limiter counts per API process. The gateway also limits sign-in attempts.
- One server only. Running several API servers has not been tried.
