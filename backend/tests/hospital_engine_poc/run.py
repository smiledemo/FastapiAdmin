"""Run the 6A engine PoC against disposable local PostgreSQL containers."""

import argparse
import hashlib
import json
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from quality import check as check_quality

FIXTURES = Path(__file__).resolve().parent
SEATUNNEL = "2.3.12"
CONNECTOR = f"connector-jdbc-{SEATUNNEL}.jar"
DRIVER = "postgresql-42.7.8.jar"
ARTIFACT_HASHES = {
    "sha512": "f77f85195429db39367447f2cb1cb90ba5663c268e606c58eb077cbd7d984e2de06638f18e000658f553a68fcbe6435c9020a0820cd137eb7bea65063c2ff1fa",
    CONNECTOR: "76c4b9b4856252f9d8629ccb0894d759a1b4b6e158e1ebc70b204952dbaea4d6",
    DRIVER: "2a32a9dcbc42d67a50ad3a0de5efd102c8d2be46720045f2cbd6689f160ab7c7",
}


def command(*args, sql=None, verify=True):
    return subprocess.run(
        args,
        input=sql,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=60,
        check=verify,
    )


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


class Database:
    def __init__(self, name, image, cleanup):
        self.name = command(
            "docker",
            "run",
            "--detach",
            "--pull=never",
            "--name",
            name,
            "--label",
            "hospital-engine-poc=true",
            "--publish",
            "127.0.0.1::5432",
            "--env",
            "POSTGRES_PASSWORD=synthetic-admin",
            image,
        ).stdout.strip()
        cleanup.callback(command, "docker", "rm", "--force", "--volumes", self.name)
        self.wait()

    def wait(self):
        for _ in range(60):
            if self.psql("SELECT 1;", verify=False).returncode == 0:
                published = command("docker", "port", self.name, "5432/tcp").stdout.strip()
                self.port = int(published.rsplit(":", 1)[1])
                return
            time.sleep(0.5)
        raise RuntimeError(f"PostgreSQL did not become ready: {self.name}")

    def psql(self, sql, *, reader=False, verify=True):
        user = "poc_reader" if reader else "postgres"
        password = "synthetic-reader" if reader else "synthetic-admin"
        return command(
            "docker",
            "exec",
            "-i",
            "-e",
            f"PGPASSWORD={password}",
            self.name,
            "psql",
            "-X",
            "-qAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-h",
            "127.0.0.1",
            "-U",
            user,
            "-d",
            "postgres",
            sql=sql,
            verify=verify,
        )

    def value(self, sql, *, reader=False):
        return self.psql(sql, reader=reader).stdout.strip()

    def jdbc_url(self):
        return f"jdbc:postgresql://127.0.0.1:{self.port}/postgres?connectTimeout=3&socketTimeout=10"


def prepare_engine(archive, workdir):
    for path, algorithm, expected in [
        (archive, "sha512", ARTIFACT_HASHES["sha512"]),
        (archive.parent / CONNECTOR, "sha256", ARTIFACT_HASHES[CONNECTOR]),
        (archive.parent / DRIVER, "sha256", ARTIFACT_HASHES[DRIVER]),
    ]:
        with path.open("rb") as artifact:
            require(hashlib.file_digest(artifact, algorithm).hexdigest() == expected, f"Checksum: {path}")
    with tarfile.open(archive) as release:
        release.extractall(workdir, filter="data")
    engine = workdir / f"apache-seatunnel-{SEATUNNEL}"
    shutil.copyfile(archive.parent / CONNECTOR, engine / "connectors" / CONNECTOR)
    plugin = engine / "plugins" / "connector-jdbc"
    plugin.mkdir()
    shutil.copyfile(archive.parent / DRIVER, plugin / DRIVER)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        engine_port = sock.getsockname()[1]
    hazelcast = engine / "config" / "hazelcast.yaml"
    config = (
        hazelcast.read_text()
        .replace(
            "  network:\n",
            "  network:\n    interfaces:\n      enabled: true\n      interfaces: [127.0.0.1]\n",
        )
        .replace("- localhost", f"- 127.0.0.1:{engine_port}")
        .replace("port: 5801", f"port: {engine_port}")
    )
    hazelcast.write_text(config)
    return engine


def collect(engine, output, name, source, staging, query, table, key):
    config = engine / "config" / f"{name}.conf"
    config.write_text(f"""
env {{
  job.mode = "BATCH"
  parallelism = 1
}}
source {{
  Jdbc {{
    url = "{source.jdbc_url()}"
    driver = "org.postgresql.Driver"
    user = "poc_reader"
    password = "synthetic-reader"
    fetch_size = 100
    query = {json.dumps(query)}
  }}
}}
sink {{
  Jdbc {{
    url = "{staging.jdbc_url()}"
    driver = "org.postgresql.Driver"
    user = "poc_writer"
    password = "synthetic-writer"
    database = "postgres"
    table = "staging.{table}"
    primary_keys = ["{key}"]
    generate_sink_sql = true
    enable_upsert = true
    schema_save_mode = "ERROR_WHEN_SCHEMA_NOT_EXIST"
    data_save_mode = "APPEND_DATA"
    batch_size = 100
  }}
}}
""")
    settings = engine / "config"
    log = output / f"{name}.log"
    started = time.monotonic()
    with log.open("w") as handle:
        result = subprocess.run(
            [
                "java",
                "-Xmx1024m",
                "-Djava.net.preferIPv4Stack=true",
                f"-Dseatunnel.config={settings / 'seatunnel.yaml'}",
                f"-Dhazelcast.config={settings / 'hazelcast.yaml'}",
                f"-Dhazelcast.client.config={settings / 'hazelcast-client.yaml'}",
                f"-Dlog4j2.configurationFile={settings / 'log4j2_client.properties'}",
                f"-Dseatunnel.logs.path={output}",
                f"-Dseatunnel.logs.file_name={name}-engine",
                "-cp",
                f"{engine / 'lib'}/*:{engine / 'starter' / 'seatunnel-starter.jar'}",
                "org.apache.seatunnel.core.starter.seatunnel.SeaTunnelClient",
                "--config",
                str(config),
                "--deploy-mode",
                "local",
            ],
            cwd=engine,
            stdout=handle,
            stderr=subprocess.STDOUT,
            timeout=120,
            check=False,
        )
    return result.returncode, round(time.monotonic() - started, 3), log


def schema_signature(source):
    return source.value(
        """
        SELECT table_name, ordinal_position, column_name, data_type,
               character_maximum_length, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'source_data'
        ORDER BY table_name, ordinal_position;
    """,
        reader=True,
    )


def assert_schema(source, expected):
    if schema_signature(source) != expected:
        raise ValueError("Source schema changed")


def watermark(source):
    return source.value(
        """
        SELECT changed_at, event_id FROM source_data.visit_changes
        ORDER BY changed_at DESC, event_id DESC LIMIT 1;
    """,
        reader=True,
    ).split("|")


def snapshot(staging):
    return json.loads(
        staging.value("""
        SELECT json_agg(json_build_array(visit_id, department, amount) ORDER BY visit_id)
        FROM staging.snapshot;
    """)
    )


def digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def run(engine, output, source, staging):
    source.psql((FIXTURES / "source.sql").read_text())
    staging.psql((FIXTURES / "staging.sql").read_text())
    require(source.value("SHOW transaction_read_only;", reader=True) == "on", "Reader must start read-only")
    require(
        source.value(
            """
        SELECT has_table_privilege(current_user, 'source_data.visits', 'SELECT')
           AND NOT has_table_privilege(current_user, 'source_data.visits', 'INSERT, UPDATE, DELETE')
           AND NOT has_table_privilege(current_user, 'source_data.visit_changes', 'INSERT, UPDATE, DELETE');
    """,
            reader=True,
        )
        == "t",
        "Unexpected synthetic source grants",
    )
    schema = schema_signature(source)
    timings = {}

    def job(name, query, table, key):
        status, elapsed, log = collect(engine, output, name, source, staging, query, table, key)
        timings[name] = elapsed
        require(status == 0, f"{name} failed (exit={status}); see {log}")

    low = watermark(source)
    job("full", "SELECT visit_id, department, amount FROM source_data.visits", "full_rows", "visit_id")
    staging.psql("INSERT INTO staging.snapshot SELECT * FROM staging.full_rows;")
    initial = snapshot(staging)
    require(initial == [[101, "A01", 25], [102, "A02", 40]], f"Unexpected full snapshot {initial}")

    source.psql("""
        BEGIN;
        UPDATE source_data.visits SET amount = 30 WHERE visit_id = 101;
        DELETE FROM source_data.visits WHERE visit_id = 102;
        INSERT INTO source_data.visits VALUES (104, 'A03', 75);
        INSERT INTO source_data.visit_changes VALUES
            (3, '2026-01-01 00:00:00', 101, 'A01', 30, 'U'),
            (4, '2026-01-01 00:00:01', 102, 'A02', 40, 'D'),
            (5, '2026-01-01 00:00:01', 104, 'A03', 75, 'U');
        COMMIT;
    """)
    high = watermark(source)
    # A post-boundary event with the same timestamp must wait for the next batch.
    source.psql("""
        BEGIN;
        INSERT INTO source_data.visit_changes VALUES (6, '2026-01-01 00:00:01', 104, 'A03', 80, 'U');
        UPDATE source_data.visits SET amount = 80 WHERE visit_id = 104;
        COMMIT;
    """)
    query = f"""SELECT event_id, visit_id, department, amount, operation FROM source_data.visit_changes
        WHERE (changed_at, event_id) > (TIMESTAMP '{low[0]}', {int(low[1])})
          AND (changed_at, event_id) <= (TIMESTAMP '{high[0]}', {int(high[1])})
        ORDER BY changed_at, event_id"""
    load = json.loads(source.value("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, reader=True))[0]

    source.psql("ALTER TABLE source_data.visit_changes ADD COLUMN extra text;")
    try:
        assert_schema(source, schema)
    except ValueError:
        require(staging.value("SELECT count(*) FROM staging.delta_rows;") == "0", "Drift staged rows")
    else:
        raise AssertionError("Source schema change was not detected")
    source.psql("ALTER TABLE source_data.visit_changes DROP COLUMN extra;")
    assert_schema(source, schema)

    # Leave a preexisting partial landing, as can happen when a job fails after a write.
    job("partial_landing", query + " LIMIT 1", "delta_rows", "event_id")
    require(staging.value("SELECT event_id FROM staging.delta_rows;") == "3", "Partial landing fixture failed")
    command("docker", "stop", "--time", "2", source.name)
    try:
        status, timings["offline"], log = collect(
            engine,
            output,
            "offline",
            source,
            staging,
            query,
            "delta_rows",
            "event_id",
        )
        require(status != 0 and "Connection refused" in log.read_text(), f"Missing connection failure: {log}")
        require(staging.value("SELECT event_id FROM staging.delta_rows;") == "3", "Failed job changed landing")
        require(snapshot(staging) == initial, "Failed job changed the snapshot")
        require(staging.value("SELECT count(*) FROM staging.applied_batches;") == "0", "Failed batch was recorded")
    finally:
        command("docker", "start", source.name)
        source.wait()

    batch_id = "synthetic-visits-" + digest([low, high])[:16]
    apply_delta = (FIXTURES / "apply_delta.sql").read_text()
    expected = json.loads(
        source.value(
            f"""
        SELECT json_agg(json_build_array(visit_id, department, amount) ORDER BY visit_id)
        FROM (
            SELECT DISTINCT ON (visit_id) visit_id, department, amount, operation
            FROM source_data.visit_changes
            WHERE (changed_at, event_id) <= (TIMESTAMP '{high[0]}', {int(high[1])})
            ORDER BY visit_id, event_id DESC
        ) latest WHERE operation = 'U';
    """,
            reader=True,
        )
    )
    require(expected == [[101, "A01", 30], [104, "A03", 75]], "Unexpected source boundary fixture")
    for name in ("incremental", "replay"):
        assert_schema(source, schema)
        job(name, query, "delta_rows", "event_id")
        require(staging.value("SELECT event_id FROM staging.delta_rows ORDER BY event_id;") == "3\n4\n5", "Incorrect bounded watermark or duplicate events")
        staging.psql(apply_delta)
        rows = snapshot(staging)
        require(rows == expected, f"{name}: incorrect update/delete/insert result {rows}")
        staging.psql(f"""
            INSERT INTO staging.applied_batches VALUES ('{batch_id}', {len(rows)}, '{digest(rows)}')
            ON CONFLICT (batch_id) DO NOTHING;
        """)
        require(staging.value("SELECT batch_id, row_count, content_sha256 FROM staging.applied_batches;") == f"{batch_id}|{len(expected)}|{digest(expected)}", "Incorrect batch reconciliation")

    return {
        "seatunnel_zeta": SEATUNNEL,
        "postgres_version": source.value("SHOW server_version;", reader=True),
        "batch_id": batch_id,
        "full_rows": len(initial),
        "full_sha256": digest(initial),
        "watermark": {"exclusive": low, "inclusive": high},
        "event_ids": [3, 4, 5],
        "incremental_rows": len(rows),
        "incremental_sha256": digest(rows),
        "replay_matches": True,
        "partial_landing_recovered": True,
        "schema_drift_blocked": True,
        "unreachable_source_recovered": True,
        "duration_seconds": timings,
        "synthetic_source_query": {
            "execution_ms": load["Execution Time"],
            "returned_rows": load["Plan"]["Actual Rows"],
            "shared_hit_blocks": load["Plan"]["Shared Hit Blocks"],
            "shared_read_blocks": load["Plan"]["Shared Read Blocks"],
        },
        "quality": check_quality(
            rows,
            batch_id,
            json.loads(source.value("SELECT json_agg(code ORDER BY code) FROM source_data.departments;", reader=True)),
            json.loads(source.value("SELECT json_agg(id ORDER BY id) FROM source_data.providers;", reader=True)),
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="SeaTunnel archive alongside the two JDBC JARs")
    parser.add_argument("--output", type=Path, required=True, help="new directory for logs and report.json")
    parser.add_argument("--postgres-image", default="postgres:16", help="locally available PostgreSQL image")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    suffix = uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix="hospital-engine-") as temporary, ExitStack() as cleanup:
        engine = prepare_engine(args.archive.resolve(), Path(temporary))
        source = Database(f"hospital-engine-source-{suffix}", args.postgres_image, cleanup)
        staging = Database(f"hospital-engine-staging-{suffix}", args.postgres_image, cleanup)
        report = run(engine, output, source, staging)
        report["postgres_image_id"] = command(
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            args.postgres_image,
        ).stdout.strip()
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(output / "report.json")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stdout or str(error)) from error
