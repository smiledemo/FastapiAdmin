#!/usr/bin/env bash
# Isolated PostgreSQL, Redis, and private S3 rehearsal. Run from the repository root.
set -euo pipefail
repo=$PWD
umask 077
case_dir=$(mktemp -d /tmp/hospital-ops.XXXXXX)
echo "Rehearsal reports: $case_dir"
suffix=$(basename "$case_dir" | sed 's/[^a-zA-Z0-9]//g' | tr '[:upper:]' '[:lower:]')
project="hospital-ops-$suffix"
restore_project="$project-restore"
env_file="$case_dir/hospital.env"
python3 - "$env_file" <<'PY'
from pathlib import Path
from secrets import token_hex
import os
import sys

path = Path(sys.argv[1])
config = {
    "DATABASE_NAME": "hospital_ops_source",
    "DATABASE_PORT": os.environ.get("HOSPITAL_OPS_PG_PORT", "15491"),
    "REDIS_PORT": os.environ.get("HOSPITAL_OPS_REDIS_PORT", "16391"),
    "MINIO_ENDPOINT": "127.0.0.1:" + os.environ.get("HOSPITAL_OPS_S3_PORT", "18391"),
    "HOSPITAL_S3_PORT": os.environ.get("HOSPITAL_OPS_S3_PORT", "18391"),
    "YUXI_USER_DATA_DIR": str(path.parent / "user-data"),
}
for name in ("SECRET_KEY", "DATABASE_PASSWORD", "REDIS_PASSWORD", "MINIO_SECRET_KEY", "HOSPITAL_ARCHIVE_S3_SECRET_KEY", "HOSPITAL_OPS_TOKEN"):
    config[name] = token_hex(24)
with path.open("x") as fh:
    for line in Path("docker/hospital-dev.env.example").read_text().splitlines():
        key, sep, value = line.partition("=")
        fh.write(f"{key}={config.get(key, value)}\n" if sep else line + "\n")
PY
compose=(docker compose -p "$project" --env-file "$env_file" -f "$repo/docker/docker-compose-hospital-dev.yaml")
cat > "$case_dir/restore-network.yml" <<YAML
networks:
  default:
    external: true
    name: ${project}_default
YAML
restored=(docker compose -p "$restore_project" --env-file "$env_file" -f "$repo/docker/docker-compose-hospital-dev.yaml" -f "$case_dir/restore-network.yml")
api_pid=
worker_pid=
cleanup() {
  if [ -n "$worker_pid" ]; then kill "$worker_pid" 2>/dev/null || true; wait "$worker_pid" 2>/dev/null || true; fi
  if [ -n "$api_pid" ]; then kill "$api_pid" 2>/dev/null || true; wait "$api_pid" 2>/dev/null || true; fi
  if [ "${HOSPITAL_OPS_KEEP_VOLUMES:-0}" = 1 ]; then
    "${restored[@]}" down || true
    "${compose[@]}" down || true
  else
    "${restored[@]}" down --volumes || true
    "${compose[@]}" down --volumes || true
  fi
}
trap cleanup EXIT
"${compose[@]}" up -d --wait postgres redis seaweedfs
set -a
source "$env_file"
set +a
export HOSPITAL_OPS_REHEARSAL_DIR="$case_dir"
export HOSPITAL_OPS_ARCHIVES="${HOSPITAL_OPS_ARCHIVES:-1000}"
export HOSPITAL_OPS_CHUNKS="${HOSPITAL_OPS_CHUNKS:-10}"
export HOSPITAL_ASSESSMENT_TEST_DATABASE_URL="postgresql+asyncpg://$DATABASE_USER:$DATABASE_PASSWORD@$DATABASE_HOST:$DATABASE_PORT/$DATABASE_NAME"
export HOSPITAL_OPS_TEST_USE_S3=1
cd "$repo/backend"
export PYTHONPATH="$repo/backend:$repo/backend/tests${PYTHONPATH:+:$PYTHONPATH}"
.venv/bin/python -m app.scripts.bootstrap_hospital_dev
# Exercise the previous release and current head before the new tables receive business data.
previous_release=20261201_hospital_knowledge_home
.venv/bin/alembic upgrade "$previous_release"
# Preserve a pre-upgrade business lookup record across the additive migration round trip.
.venv/bin/python - <<'PY_MARKER'
import asyncio
from importlib import import_module

from app.api.v1.module_platform.tenant.model import TenantModel
from app.core.database import async_db_session, async_engine

import_module("app.scripts.initialize")

async def seed_marker():
    async with async_db_session.begin() as db:
        db.add(TenantModel(code="SYSTEM", name="系统租户"))
        await db.flush()
        db.add(TenantModel(code="OPSUPGRADEBASELINE", name="升级保留样本"))
    await async_engine.dispose()

asyncio.run(seed_marker())
PY_MARKER
.venv/bin/alembic upgrade head
.venv/bin/alembic downgrade "$previous_release"
.venv/bin/alembic upgrade head

retained=$("${compose[@]}" exec -T postgres sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT code FROM platform_tenant WHERE id=2"')
test "$retained" = OPSUPGRADEBASELINE
if [ "${HOSPITAL_OPS_INCLUDE_INTEGRATION:-0}" = 1 ]; then
  export HOSPITAL_INVENTORY_TEST_DATABASE_URL="$HOSPITAL_ASSESSMENT_TEST_DATABASE_URL"
  .venv/bin/pytest -q --tb=short --show-capture=no tests/test_hospital_integration_inventory.py
fi
.venv/bin/pytest -q --tb=short --show-capture=no tests/test_hospital_assessment.py
.venv/bin/python -m hospital_ops_fixture
tenant=$(sed -n '1p' "$case_dir/selection")
version=$(sed -n '2p' "$case_dir/selection")
reader=$(sed -n '3p' "$case_dir/selection")
denied=$(sed -n '4p' "$case_dir/selection")
round=$(sed -n '5p' "$case_dir/selection")
run=$(sed -n '6p' "$case_dir/selection")
api_port=${HOSPITAL_OPS_HTTP_PORT:-18191}
export HOSPITAL_OPS_BASE_URL="http://127.0.0.1:$api_port"
.venv/bin/uvicorn hospital_ops_fixture:app --host 127.0.0.1 --port "$api_port" > "$case_dir/api.log" 2>&1 &
api_pid=$!
.venv/bin/arq app.ai_services.worker.WorkerSettings > "$case_dir/worker.log" 2>&1 &
worker_pid=$!
export HOSPITAL_OPS_WORKER_PID="$worker_pid"
.venv/bin/python - "$case_dir/metrics.txt" <<'PY'
import os
import sys
import time
from pathlib import Path

import httpx

url = os.environ["HOSPITAL_OPS_BASE_URL"] + "/hospital/operations/metrics"
headers = {"Authorization": "Bearer " + os.environ["HOSPITAL_OPS_TOKEN"]}
for _ in range(60):
    os.kill(int(os.environ["HOSPITAL_OPS_WORKER_PID"]), 0)
    try:
        result = httpx.get(url, headers=headers, timeout=8)
        result.raise_for_status()
        values = result.text
        if 'hospital_worker_up{worker="metric_run"} 1' in values:
            break
    except httpx.HTTPError:
        pass
    time.sleep(1)
else:
    raise SystemExit("Worker or API unavailable; inspect rehearsal logs")
assert 'hospital_dependency_up{dependency="archive_storage"} 1' in values, values[:400]
assert 'hospital_dependency_up{dependency="database"} 1' in values
assert 'hospital_dependency_up{dependency="redis"} 1' in values
assert 'hospital_collection_unknown ' in values
assert 'hospital_collection_quality_results_15m{outcome="error"} ' in values
assert httpx.get(url).status_code == 401
Path(sys.argv[1]).write_text(values)
PY
.venv/bin/python -m app.plugin.module_hospital.operations.load \
  --base-url "$HOSPITAL_OPS_BASE_URL" --token-file "$case_dir/reader.token" --denied-token-file "$case_dir/denied.token" \
  --query 十月质量报告 --mode body --expected-version "$version" \
  --requests "${HOSPITAL_OPS_REQUESTS:-96}" --concurrency ${HOSPITAL_OPS_CONCURRENCY:-1 8 24} > "$case_dir/load.json"
kill "$worker_pid"
wait "$worker_pid" || true
worker_pid=
# Stop uploads and background jobs before capturing PostgreSQL and storage.
snapshot=(.venv/bin/python -m app.plugin.module_hospital.operations.recovery snapshot --tenant "$tenant" --version-id "$version" --reader-id "$reader" --denied-id "$denied" --round-id "$round" --run-id "$run")
if [ "${HOSPITAL_OPS_INCLUDE_INTEGRATION:-0}" = 1 ]; then
  snapshot+=(--submission-id "$(sed -n '7p' "$case_dir/selection")"
    --integration-reader-id "$(sed -n '8p' "$case_dir/selection")"
    --match-id "$(sed -n '9p' "$case_dir/selection")"
    --replay-id "$(sed -n '10p' "$case_dir/selection")"
    --reconciliation-report-id "$(sed -n '11p' "$case_dir/selection")")
fi
"${snapshot[@]}" > "$case_dir/before.json"
"${compose[@]}" exec -T postgres sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$case_dir/hospital.dump"
"${compose[@]}" stop seaweedfs
.venv/bin/python - "$case_dir/fault-metrics.txt" <<'PY'
import os
import sys
import time
from pathlib import Path

import httpx

for _ in range(45):
    response = httpx.get(
        os.environ["HOSPITAL_OPS_BASE_URL"] + "/hospital/operations/metrics",
        headers={"Authorization": "Bearer " + os.environ["HOSPITAL_OPS_TOKEN"]},
    )
    assert response.status_code == 200
    assert 'hospital_dependency_up{dependency="archive_storage"} 0' in response.text
    if 'hospital_worker_up{worker="metric_run"} 0' in response.text:
        break
    time.sleep(1)
else:
    raise SystemExit("Worker heartbeat did not expire")
Path(sys.argv[1]).write_text(response.text)
PY
kill "$api_pid"
wait "$api_pid" || true
api_pid=
mkdir "$case_dir/storage"
source_container=$("${compose[@]}" ps -aq seaweedfs)
docker cp "$source_container:/data/." "$case_dir/storage/"
restore_start=$(.venv/bin/python -c 'import time; print(time.monotonic())')
restore_db="hospital_ops_restored"
"${compose[@]}" exec -T postgres sh -ec 'createdb -U "$POSTGRES_USER" "$1"' sh "$restore_db"
"${compose[@]}" exec -T postgres sh -ec 'pg_restore --exit-on-error --no-owner -U "$POSTGRES_USER" -d "$1"' sh "$restore_db" < "$case_dir/hospital.dump"
"${restored[@]}" create seaweedfs
restored_container=$("${restored[@]}" ps -aq seaweedfs)
docker cp "$case_dir/storage/." "$restored_container:/data/"
"${restored[@]}" up -d --wait seaweedfs
DATABASE_NAME="$restore_db" "${snapshot[@]}" > "$case_dir/after.json"
.venv/bin/python -m app.plugin.module_hospital.operations.recovery compare "$case_dir/before.json" "$case_dir/after.json"
.venv/bin/python - "$restore_start" <<'PY'
import json
import sys
import time
print(json.dumps({"isolated_restore_seconds": round(time.monotonic() - float(sys.argv[1]), 2)}))
PY
cat "$case_dir/load.json"
