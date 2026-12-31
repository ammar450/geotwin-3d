# Deployment

## Production

```sh
cp .env.example .env      # set POSTGRES_PASSWORD before the first start
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

This requires a password, uses secure cookies and closes registration. To create the first account,
start once with `GEOTWIN_ALLOW_REGISTRATION=true`. Only the gateway has a port, and only on
127.0.0.1. Put a TLS proxy such as Caddy in front and send `X-Forwarded-Proto: https`.

Set `WORKER_MEMORY`, `WORKER_CPUS` and `WORKER_CONCURRENCY` to fit your machine. There is no GPU
profile, because nothing in this version uses a GPU on the server.

## Maps

- **Offline street maps**: put a `.pmtiles` file with Protomaps layers into the folder `basemaps` of
  the storage volume. It appears as a light and a dark map in every project.
- **Online services**: add the host to `GEOTWIN_MAP_HOSTS` and restart. Editors can then add XYZ, TMS,
  WMS or WMTS addresses under View. Check the terms of each service. The public OpenStreetMap
  server is meant for light use only.
- **Google Photorealistic 3D**: set `GEOTWIN_GOOGLE_MAPS_KEY`. Google charges for use, so read its
  current prices and set a quota first. The browser sees the key: restrict it to your website. The
  tiles are only shown, never stored, measured or analysed. This was not tested with a real key.
  Google does not offer these tiles to new projects with a billing address in the European Economic Area.
- **Cesium ion imagery**: set `GEOTWIN_CESIUM_ION_TOKEN`. The images come from Bing
  servers. Browsers see the token, so give it only the `assets:read` permission. Free ion accounts are not
  for commercial use.

## Operation

- `/api/health/live` and `/api/health/ready` report state. `/metrics` is only reachable inside the
  Docker network.
- Logs are JSON lines: `docker compose logs api worker`.
- Database migrations run at every start, before the API.

## Backup and restore

```sh
sh infra/scripts/backup.sh                      # writes backups/<time>
sh infra/scripts/restore.sh backups/<time> --yes   # replaces all current data
```

On Windows run them in Git Bash or WSL. API and worker stop during a backup: 60 seconds for 430 MB
on the test machine. With the production file, first set
`COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml` (on Windows with `;`).

Test a restore without touching live data by using another project name and port:

```sh
COMPOSE_PROJECT_NAME=geotwin-restore GEOTWIN_PORT=3081 sh infra/scripts/restore.sh backups/<time> --yes
```

This was done on 2026-12-30. All 29 tables and 398 files were identical to the original.

## Troubleshooting

| Problem | Solution |
|---|---|
| Port 3080 is taken | Set `GEOTWIN_PORT` in `.env` |
| A dataset "needs a coordinate system" | The file names none. Choose it in the dataset panel, or place the data with control points |
| Data floats above or below the ground | The heights have another reference. Set the height correction in the dataset panel |
| Import stops at a memory error | Raise `WORKER_MEMORY`, or thin the cloud first |
| Password error of the database after changing `.env` | PostgreSQL keeps the password from the first start. Change it with `ALTER USER` |
| 3D view is slow | Check `chrome://gpu`. Without hardware acceleration the browser draws in software |
| A map "does not answer" or "answers slowly" | The service has a problem. Choose an offline map under View |
| The first view of a city takes long | Switch off the photo over the roofs in the layer settings |
| Docker stops answering | Check the free space of the drive that holds Docker's disk file. `docker builder prune -a` clears old build steps |
| Sign-in does not last | `GEOTWIN_COOKIE_SECURE=true` needs HTTPS |
