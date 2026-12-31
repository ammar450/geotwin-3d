FROM python:3.12-slim-bookworm AS build
WORKDIR /build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock .
RUN python -m venv /venv && /venv/bin/pip install --only-binary=:all: -r requirements.lock

FROM python:3.12-slim-bookworm
# libexpat and libgomp are needed by the GDAL and GICP wheels.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libexpat1 libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home --shell /usr/sbin/nologin geotwin \
 && install -d -o geotwin -g geotwin /data
ENV PATH=/venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GEOTWIN_STORAGE_ROOT=/data
WORKDIR /app
COPY --from=build /venv /venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY geotwin ./geotwin
USER geotwin
EXPOSE 8000
CMD ["uvicorn", "geotwin.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log", "--timeout-worker-healthcheck", "60"]
