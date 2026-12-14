"""Exercise the production CollectorAdapter transport with isolated synthetic PostgreSQL data."""

import argparse
import asyncio
import os
import socket
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
from run import Database, prepare_engine

from app.plugin.module_hospital.integration.collection_reconciliation import compare_snapshots
from app.plugin.module_hospital.integration.collector_adapter import Binding, CollectionInput, CollectorConfig, Cursor, SeaTunnelCollector, job_config, metric_count, snapshot_name
from app.plugin.module_hospital.integration.quality_adapter import GXCoreAdapter, Rule, quality_snapshot


async def verify(source, stage, endpoint, quality_python):
    source.psql("""
        CREATE ROLE poc_reader LOGIN PASSWORD 'synthetic-reader';
        CREATE SCHEMA source_data;
        CREATE TABLE source_data.events (event_id bigint PRIMARY KEY, changed_at timestamptz, masked_code text, hidden text);
        INSERT INTO source_data.events VALUES
        (1,'2026-01-01 00:00Z','a','hidden'),(2,'2026-01-01 00:00Z','b','hidden'),
        (3,'2026-01-01 00:01Z','c','hidden'),(4,'2026-01-01 00:01Z','d','hidden');
        GRANT USAGE ON SCHEMA source_data TO poc_reader;
        GRANT SELECT (event_id, changed_at, masked_code) ON source_data.events TO poc_reader;
        CREATE FUNCTION source_data.slow(bigint) RETURNS bigint LANGUAGE plpgsql VOLATILE AS $$
        BEGIN PERFORM pg_sleep(8); RETURN $1; END; $$;
        CREATE VIEW source_data.slow_events AS SELECT source_data.slow(event_id) AS event_id, changed_at, masked_code FROM source_data.events;
        GRANT SELECT ON source_data.slow_events TO poc_reader;
    """)
    stage.psql("CREATE ROLE stage_writer LOGIN PASSWORD 'synthetic-writer'; CREATE SCHEMA staging AUTHORIZATION stage_writer;")
    binding = Binding.model_validate(
        {
            "tenant_id": 2,
            "interface_id": 1,
            "source_revision": 1,
            "template": "copy",
            "version": "v1",
            "target_ref": "events",
            "credential_ref": "cred:reader",
            "network_ref": "isolated",
            "source": {"host": "127.0.0.1", "port": source.port, "database": "postgres", "user": "poc_reader", "password": "synthetic-reader"},
            "source_schema": "source_data",
            "source_table": "events",
            "staging": {"host": "127.0.0.1", "port": stage.port, "database": "postgres", "user": "stage_writer", "password": "synthetic-writer"},
            "staging_schema": "staging",
            "columns": ["event_id", "changed_at", "masked_code"],
            "order_by": ["event_id"],
            "watermark": ["changed_at", "event_id"],
            "service_window": "全天",
            "timezone": "Asia/Shanghai",
            "window_start": "00:00",
            "window_end": "00:00",
        }
    )
    adapter = SeaTunnelCollector(CollectorConfig(endpoint=endpoint, engine_ref="local-fixture", bindings=[binding]))
    data = CollectionInput.model_validate(
        {
            "interface_id": 1,
            "request_key": "first",
            "template": "copy",
            "fields": ["event_id", "changed_at", "masked_code"],
            "lower": {"changed_at": "2026-01-01T00:00:00Z", "event_id": 1},
            "upper": {"changed_at": "2026-01-01T00:01:00Z", "event_id": 3},
        }
    )

    async def final(job):
        for _ in range(100):
            current = await adapter.status(job)
            if current and current["status"] in ("succeeded", "failed", "canceled"):
                return current
            await asyncio.sleep(0.25)
        raise AssertionError("engine terminal state missing")

    snapshot_binding = binding.model_copy(update={"watermark": None})
    snapshot_request = data.model_copy(update={"lower": None, "upper": None})
    empty_request = data.model_copy(
        update={
            "lower": Cursor(changed_at=data.upper.changed_at, event_id=4),
            "upper": Cursor(changed_at=data.upper.changed_at, event_id=5),
        }
    )
    snapshots = {}
    for job, current_binding, request, limit, expected in (
        ("78100234", binding, data, 3, "2|b\n3|c"),
        ("78100239", binding, data, 3, "2|b\n3|c"),
        ("78100236", binding, data, 1, "2|b"),
        ("78100237", snapshot_binding, snapshot_request, 5, "1|a\n2|b\n3|c\n4|d"),
        ("78100238", binding, empty_request, 3, ""),
    ):
        assert await adapter.status(job) is None
        table = snapshot_name(binding.tenant_id, job)
        await adapter.submit(job, job_config(current_binding, request, timeout=10, limit=limit, snapshot=table))
        result = await final(job)
        assert result["status"] == "succeeded"
        assert metric_count(result["metrics"], "SourceReceivedCount") == len(expected.splitlines())
        assert await adapter.result(job) == len(expected.splitlines())
        actual = stage.value(f"SELECT event_id, masked_code FROM staging.{table} ORDER BY event_id;")
        assert actual == expected, (actual, expected)
        snapshots[job] = SimpleNamespace(
            tenant_id=binding.tenant_id,
            external_id=job,
            snapshot_ref=f"staging.{table}",
            request=request.model_dump(mode="json"),
            row_count=len(expected.splitlines()),
        )
        print(f"{job}: succeeded, written={len(expected.splitlines())}, limit={limit}", flush=True)
    original, replay = snapshots["78100234"], snapshots["78100239"]
    matched = await compare_snapshots(binding, replay, original)
    assert matched["outcome"] == "matched" and matched["candidate"]["sha256"] == matched["baseline"]["sha256"], (
        matched,
        stage.value(f"SELECT changed_at, pg_typeof(changed_at) FROM {original.snapshot_ref} ORDER BY event_id;"),
    )
    if quality_python:
        rules = [
            Rule(id="required", field="masked_code", kind="not_null"),
            Rule(id="unique", field="event_id", kind="unique"),
            Rule(id="department", field="masked_code", kind="in_set", values=["b"]),
            Rule(id="range", field="event_id", kind="between", minimum=2, maximum=3),
        ]
        engine = GXCoreAdapter(quality_python)
        snapshot = await quality_snapshot(binding, original, rules)
        assert snapshot.digest == matched["baseline"]["sha256"]
        observed = await engine.evaluate(rules, snapshot.rows)
        assert observed.results[2].failure_mask == "Ag=="
        assert snapshot.locators[1][1] == "3"
        assert [item.unexpected_count for item in observed.results] == [0, 0, 1, 0]
        assert all(item.element_count == 2 for item in observed.results)
        empty = await quality_snapshot(binding, snapshots["78100238"], rules)
        empty_result = await engine.evaluate(rules, empty.rows)
        assert all(item.element_count == item.unexpected_count == 0 for item in empty_result.results)
        print("quality: GX Core 1.9.3 verified actual staged rows, one invalid code and an empty snapshot", flush=True)
    assert (await compare_snapshots(binding, snapshots["78100238"], None))["outcome"] == "recovered"
    stage.psql(f"UPDATE {replay.snapshot_ref} SET masked_code = 'changed' WHERE event_id = 2;")
    delta = await compare_snapshots(binding, replay, original)
    assert (delta["outcome"], delta["added"], delta["missing"], delta["changed"]) == ("different", 0, 0, 1)
    stage.psql(f"UPDATE {replay.snapshot_ref} SET event_id = 4 WHERE event_id = 2;")
    moved = await compare_snapshots(binding, replay, original)
    assert (moved["outcome"], moved["added"], moved["missing"], moved["changed"]) == ("different", 1, 1, 0)
    stage.psql(f"DELETE FROM {replay.snapshot_ref} WHERE event_id = 4;")
    assert (await compare_snapshots(binding, replay, original))["outcome"] == "invalid_snapshot"
    assert stage.value(f"SELECT count(*) FROM {original.snapshot_ref};") == "2"
    print("replay: same digest, changed value, added/missing keys, invalid row count; original retained", flush=True)
    slow = binding.model_copy(update={"source_table": "slow_events"})
    job = "78100235"
    await adapter.submit(job, job_config(slow, data, timeout=30, limit=3, snapshot="snapshot_" + job))
    await adapter.cancel(job)
    result = await final(job)
    assert result["status"] == "canceled"
    print(f"{job}: canceled", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--postgres-image", default="postgres:16")
    parser.add_argument("--quality-python", help="Python executable in the isolated GX Core environment")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="collector-zeta-") as tmp, ExitStack() as cleanup:
        root = Path(tmp)
        source = Database(f"hospital-collector-source-{uuid4().hex[:10]}", args.postgres_image, cleanup)
        stage = Database(f"hospital-collector-stage-{uuid4().hex[:10]}", args.postgres_image, cleanup)
        engine = prepare_engine(args.archive.resolve(), root)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = engine / "config" / "seatunnel.yaml"
        config.write_text(config.read_text().replace("port: 8080", f"port: {port}").replace("/tmp/seatunnel/checkpoint_snapshot", str(root / "checkpoints")))
        options = engine / "config" / "jvm_options"
        options.write_text(options.read_text().replace("-XX:+UseG1GC", ""))
        log = cleanup.enter_context((args.output / "engine.log").open("w"))
        env = dict(os.environ, JAVA_OPTS="-Xmx1024m -Djava.net.preferIPv4Stack=true")
        process = subprocess.Popen(["bash", str(engine / "bin" / "seatunnel-cluster.sh")], cwd=engine, stdout=log, stderr=subprocess.STDOUT, env=env)

        def stop():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)

        cleanup.callback(stop)

        async def start():
            endpoint = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(timeout=1, trust_env=False) as client:
                for _ in range(120):
                    try:
                        if (await client.get(endpoint + "/running-jobs")).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if process.poll() is not None:
                        raise RuntimeError(f"SeaTunnel exited with {process.returncode}")
                    await asyncio.sleep(0.25)
                else:
                    raise RuntimeError("SeaTunnel REST startup timed out")
            await verify(source, stage, endpoint, args.quality_python)

        asyncio.run(start())


if __name__ == "__main__":
    main()
