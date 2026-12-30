#!/bin/sh
# Replaces ALL current data with a backup:  sh infra/scripts/restore.sh <folder> --yes
set -eu
# Keeps Git Bash on Windows from rewriting container paths.
export MSYS_NO_PATHCONV=1
from="${1:?Name the backup folder}"
[ "${2:-}" = "--yes" ] || { echo "This deletes the current database and files. Add --yes to go on."; exit 1; }
(cd "$from" && sha256sum -c SHA256SUMS)
docker compose up -d --wait db valkey
docker compose stop api worker >/dev/null 2>&1 || true
docker compose exec -T db dropdb -U geotwin --if-exists --force geotwin
docker compose exec -T db createdb -U geotwin geotwin
docker compose exec -T db pg_restore -U geotwin -d geotwin --no-owner --exit-on-error < "$from/database.dump"
docker compose run --rm -T --no-deps --entrypoint sh worker -c 'find /data -mindepth 1 -delete && tar -C /data -xf -' < "$from/storage.tar"
docker compose up -d --wait
echo "Restored from $from"
