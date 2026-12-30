#!/bin/sh
# Saves database and files into one folder:  sh infra/scripts/backup.sh [folder]
# New uploads wait while the copy runs, so database and files belong together.
set -eu
# Keeps Git Bash on Windows from rewriting container paths.
export MSYS_NO_PATHCONV=1
out="${1:-backups/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$out"
running=$(docker compose ps --status running --services | grep -E '^(api|worker)$' || true)
resume() { [ -z "$running" ] || docker compose start $running >/dev/null; }
trap resume EXIT
[ -z "$running" ] || docker compose stop $running >/dev/null
docker compose exec -T db pg_dump -U geotwin -d geotwin --format=custom > "$out/database.dump"
docker compose run --rm -T --no-deps --entrypoint tar worker -C /data -cf - . > "$out/storage.tar"
(cd "$out" && sha256sum database.dump storage.tar > SHA256SUMS)
echo "Backup written to $out"
