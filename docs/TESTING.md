# Testing

```sh
cd apps/api && export PYTHONPATH=.        # needs the database of docker-compose.dev.yml
pytest --cov                              # tests, coverage of at least 85 % expected
ruff check geotwin tests && mypy

cd apps/web
npm run lint && npm run typecheck && npm test
npx playwright install chromium
GEOTWIN_URL=http://localhost:3080 npx playwright test    # against a running deployment
```

The browser journey creates its own account and needs `python datasets/make_synthetic.py` first.
Set `GEOTWIN_SCREENSHOTS=folder` to keep pictures.

To run backend parts at the same time, give each its own database suffix, for example
`GEOTWIN_TEST_DB_SUFFIX=_a`.

`rendering.spec.ts` cuts off the internet and checks drawing offline, ground heights, mode changes, failing
and silent map services, damaged tiles and the saved picture.

`sharing.spec.ts` follows the OGC links as a GIS program does, records a video and plays it, and opens an
invitation in a second browser.

## Last results

On 2026-12-31, Windows 11 with Docker Desktop:

| Suite | Result |
|---|---|
| Backend | 149 passed. Coverage was last measured on 2026-12-30: 86 % |
| Web unit and component tests, including accessibility rules | 64 passed |
| Browser tests against the containers: 13 journey, 7 rendering, 4 sharing | 24 passed |
| Linting, formatting, types | no problems |
| Backup restored into an empty deployment (2026-12-30) | all tables and files identical |

## Numerical accuracy

| Check | Reference | Tolerance in the test |
|---|---|---|
| British National Grid | Ordnance Survey worked example | 1 cm |
| Geocentric coordinates | Ordnance Survey worked example | 2 mm |
| Projection and back | itself | 1 mm |
| Seven-parameter fit from control points | known matrix | 1e-6 |
| Distance, area | calculated by hand | 0.1 mm, 0.001 m² |
| Drawn terrain height in the browser | GeoSN DGM1 file | 0.3 m |
| Volume of a cone | π r² h / 3 | 0.2 % |
| Cut and fill of boxes | exact | 0.1 % |
| Signed cloud distance, 5 cm subsidence with noise | 0.05 m | 1.2 cm |
| Alignment, 2.06° rotation | known | 0.05° |

These tolerances are about the calculation. Real results are never better than the survey itself.
