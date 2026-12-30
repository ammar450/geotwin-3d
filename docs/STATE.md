# State of the work

Updated 2026-12-30.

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

## Next steps

1. Push to GitHub and watch the first CI run. The workflow has never run on GitHub.
2. Continue with [ROADMAP.md](../ROADMAP.md).

## Not verified

- Linux host. Everything ran on Windows 11 with Docker Desktop (WSL2).
- `docker-compose.prod.yml` behind a real TLS proxy. Only its configuration was checked.
- The assistant with a real language model.
- Several API servers, and use by many people at once.
