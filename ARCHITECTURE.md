# Architecture

A modular monolith with background workers. API and worker share one Python package and one image.

```mermaid
flowchart LR
  B[Browser<br/>Next.js, CesiumJS, MapLibre] -->|:3080| G[nginx gateway]
  G -->|/| W[web]
  G -->|/api| A[FastAPI]
  A --> D[(PostGIS)]
  A --> Q[(Valkey)]
  A --> F[(File storage)]
  Q --> K[Celery worker<br/>no internet, read-only system]
  K --> D
  K --> F
```

| Path | Content |
|---|---|
| `apps/api/geotwin/importers` | One adapter per format, in a registry |
| `apps/api/geotwin/geo` | Pure numerical code: CRS, registration, change, terrain, 3D Tiles |
| `apps/api/geotwin/analysis` | Tool registry: parameters, units, results |
| `apps/api/geotwin/routers` | HTTP API and authorization |
| `apps/api/geotwin/ai` | Assistant and optional model adapter |
| `apps/web/src` | `map` (Cesium, MapLibre), `panels`, `components`, `lib` |
| `packages/contracts` | Generated OpenAPI and tool schemas, checked by tests on both sides |
| `infra`, `datasets` | Gateway, backup, demo data |

## From file to map

```mermaid
flowchart LR
  U[Upload in chunks] --> C[SHA-256, size, format check] --> R[(raw: never changed)]
  R --> J[Import job] --> N[(normalized: metric CRS)]
  J -->|no CRS in file| H[Waits for the user]
  H --> J
  N --> T[(render: 3D Tiles, COG)] --> V[2D and 3D view]
  N --> X[Analysis job] --> E[(result files and values)]
```

Raw, normalized, render and result files live in separate folders. Every step appends to the
dataset's provenance: tool versions, transformation, parameters and time. Measurements use the
project's metric coordinate system, never degrees. An unknown vertical datum is reported and stays
unknown until someone sets a height correction.

## Database

```mermaid
erDiagram
  ORGANIZATION ||--o{ WORKSPACE : has
  ORGANIZATION ||--o{ MEMBERSHIP : has
  APP_USER ||--o{ MEMBERSHIP : has
  WORKSPACE ||--o{ PROJECT : groups
  PROJECT ||--o{ SITE : has
  PROJECT ||--o{ SURVEY : has
  PROJECT ||--o{ DATASET : has
  SURVEY o|--o{ DATASET : dates
  DATASET ||--o{ DATASET_VERSION : has
  DATASET ||--o{ FEATURE : contains
  PROJECT ||--o{ ASSET : has
  ASSET_TYPE o|--o{ ASSET : describes
  DATASET o|--o{ ASSET : "source component"
  ASSET ||--o{ ASSET_RELATIONSHIP : links
  ASSET ||--o{ INSPECTION : has
  INSPECTION o|--o{ DEFECT : finds
  ASSET ||--o{ DEFECT : has
  DEFECT o|--o{ MAINTENANCE_TASK : fixes
  ANALYSIS_JOB o|--o| ANALYSIS_RESULT : makes
  PROJECT ||--o{ AUDIT_EVENT : "logged in"
```

## Decisions

1. **3D Tiles for all 3D data.** One streaming format for clouds and models. Clouds use our own
   additive octree writer, so classes and change values travel with each point. COPC files are
   therefore read and tiled again.
2. **small_gicp instead of Open3D, laspy instead of PDAL.** Same methods with a much smaller image.
3. **No LangGraph.** The assistant selects one typed query. A graph would add nothing. A model, if
   configured, only picks a tool and arguments, which are validated like any request.
4. **Files on disk behind a small adapter.** S3 can be added in `storage.py`.
5. **Sessions, not JWT.** Random tokens stored as hashes can be revoked at once.
6. **Strangers get 404, not 403.** The API does not reveal that a project exists.
7. **Configuration inside the gateway image.** Docker Desktop could not mount files from some drives.
8. **No multisampling, sky or fog in 3D.** This raised the frame rate from about 15 to 30 fps on
   integrated graphics.
   Since the quality levels exist, this describes "Balanced". "Ultra" adds shadows and multisampling.
9. **Terrain tiles are made on request.** The API cuts quantized-mesh tiles from the stored elevation
   file. No extra terrain service, and a corrected height applies at once.
10. **Splats are repacked as SPZ in glTF.** Cesium draws splats only from this form. They keep their
    own axes and the tileset carries the position, because turning the colour functions loses detail.
11. **Photo meshes get simplified parents, never simplified leaves.** Close up you always see the
    original triangles and textures.
12. **Map services are contacted by the browser, not by the server.** The operator lists the allowed
    hosts, which also form the Content Security Policy. A server-side proxy would open an SSRF path.
13. **One height reference per project, no silent geoid shift.** Shifting only the display would make
    drawn and measured heights differ.
14. **Access keys belong to a person and a project.** They read the OGC service only and use the
    person's current role, so they end with the membership. Only a hash is stored.
15. **No heights in OGC coordinates.** The standard's 3D system means ellipsoidal heights. Ours refer
    to the project's vertical datum, so points carry `height_m` as an attribute instead.
16. **Links instead of e-mail for invitations and new passwords.** They work once and keep the secret
    behind `#`, so it reaches no server log. An administrator cannot make a password link for somebody
    who also belongs to another organization, because that would open the other one too.
