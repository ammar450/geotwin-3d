# Contributing

## Setup

```sh
docker compose -f docker-compose.dev.yml up -d       # database on 55432, queue on 56379
python -m venv .venv && . .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r apps/api/requirements-dev.lock
python datasets/make_synthetic.py
cd apps/api && export PYTHONPATH=.
alembic upgrade head
uvicorn geotwin.main:app --port 8100                 # and in a second terminal:
celery -A geotwin.worker worker --pool solo
cd apps/web && npm ci && npm run dev                 # http://localhost:3000
```

Run the checks in [docs/TESTING.md](docs/TESTING.md) before opening a pull request.

## New format

Write a function in `apps/api/geotwin/importers` with the `@register` decorator. It reads the file,
reports progress and returns metric geometry, bounds, statistics and the coordinate system it found.
If the file has none, say so. Never guess. Add a small file with known values to `tests/samples.py`.

## New analysis tool

Write a function with the `@tool` decorator in `apps/api/geotwin/analysis`, with a Pydantic model for
the parameters. Name values with their unit (`fill_m3`). Test it with a shape whose answer you can
calculate. Run `UPDATE_CONTRACTS=1 pytest -k contract`, then add the form in the web app. A test fails
if the form and the schema differ.

By contributing you agree to the Apache License 2.0.
