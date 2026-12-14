#!/usr/bin/env bash
# Run from the repository root. Keep the isolated stack available for manual validation.
set -euo pipefail
umask 077
if [ "$#" -lt 1 ]; then
  echo "Usage: bash backend/tests/hospital_acceptance_lab.sh NEW_DIRECTORY [prepare options]" >&2
  exit 2
fi
repo=$PWD
target=$1
shift
case "$target" in
  /*) ;;
  *) target="$repo/$target" ;;
esac
cd "$repo/backend"
target=$(.venv/bin/python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$target")
if [ "${1:-}" = "--resume" ]; then
  if [ -f "$target/selection.json" ]; then
    printf '模拟验收环境已初始化：%s\n' "$target"
    exit 0
  fi
  project=$(cat "$target/compose-project")
else
  .venv/bin/python -m app.scripts.hospital_acceptance_lab prepare "$target" "$@"
  project="hospital-acceptance-$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(5))')"
  printf '%s\n' "$project" > "$target/compose-project"
fi
case "$project" in
  hospital-acceptance-??????????) ;;
  *) exit 2 ;;
esac
set -a
source "$target/hospital.env"
set +a
compose=(docker compose -p "$project" --env-file "$target/hospital.env" -f "$repo/docker/docker-compose-hospital-dev.yaml")
"${compose[@]}" up -d --wait postgres redis seaweedfs
platform=$("${compose[@]}" exec -T postgres sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select to_regclass('\''platform_tenant'\'')"')
if [ -z "$platform" ]; then
  .venv/bin/python -m app.scripts.bootstrap_hospital_dev
fi
.venv/bin/alembic upgrade head
.venv/bin/python -m app.scripts.hospital_acceptance_lab seed "$target" --zeta-port "$SIM_ZETA_PORT"
printf '模拟验收环境已初始化：%s\n' "$target"
