"""Measure authenticated archive search against a provisioned test environment."""

import argparse
import asyncio
import json
from collections import Counter
from math import ceil
from pathlib import Path
from time import perf_counter

import httpx


def percentile(samples, fraction):
    ordered = sorted(samples)
    return round(ordered[ceil(len(ordered) * fraction) - 1] * 1000, 2)


async def sample(client, query, expected, deadline_ms, concurrency, requests, *, denied_client=None):
    sequence = iter(range(requests))
    durations = []
    failures = Counter()

    async def exercise():
        for _ in sequence:
            start = perf_counter()
            try:
                response = await client.post("hospital/archives/search", json=query)
                response.raise_for_status()
                ids = {row["id"] for row in response.json()["data"]["items"]}
                if expected not in ids:
                    failures["expected_version_missing"] += 1
            except httpx.HTTPStatusError as exc:
                failures[f"http_{exc.response.status_code}"] += 1
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                failures["transport_or_invalid_payload"] += 1
            durations.append(perf_counter() - start)

    started = perf_counter()
    await asyncio.gather(*(exercise() for _ in range(concurrency)))
    elapsed = perf_counter() - started
    if denied_client:
        try:
            response = await denied_client.post("hospital/archives/search", json=query)
            response.raise_for_status()
            if response.json()["data"]["items"]:
                failures["unexpected_unauthorized_results"] += 1
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            failures["unauthorized_probe_failed"] += 1
    p95 = percentile(durations, 0.95)
    return {
        "concurrency": concurrency, "requests": requests, "p50_ms": percentile(durations, 0.50),
        "p95_ms": p95, "p99_ms": percentile(durations, 0.99), "requests_per_second": round(requests / elapsed, 2),
        "failures": dict(failures), "ok": p95 <= deadline_ms and not failures,
    }


async def run(args):
    timeout = max(10, args.p95_ms / 1000 * 2)
    query = {"q": args.query, "mode": args.mode}
    async with (
        httpx.AsyncClient(base_url=args.base_url.rstrip("/") + "/", timeout=timeout,
                          headers={"Authorization": "Bearer " + args.token_file.read_text().strip()}) as client,
        httpx.AsyncClient(base_url=args.base_url.rstrip("/") + "/", timeout=timeout,
                          headers={"Authorization": "Bearer " + args.denied_token_file.read_text().strip()}) as rejected,
    ):
        results = []
        for concurrency in args.concurrency:
            results.append(await sample(client, query, args.expected_version, args.p95_ms, concurrency, args.requests, denied_client=rejected))
    result = {
        "scenario": "ordinary_archive_search", "mode": args.mode,
        "target_p95_ms": args.p95_ms, "results": results, "ok": all(row["ok"] for row in results),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="实际 API 前缀，例如 http://127.0.0.1:18001/")
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--denied-token-file", required=True, type=Path)
    parser.add_argument("--query", required=True)
    parser.add_argument("--mode", choices=("all", "body", "metadata"), default="all")
    parser.add_argument("--expected-version", required=True, type=int)
    parser.add_argument("--requests", type=int, default=96, help="每档并发的请求次数")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 8, 24])
    parser.add_argument("--p95-ms", type=int, default=3000)
    args = parser.parse_args()
    if min(args.concurrency) <= 0 or max(args.concurrency) > args.requests or args.p95_ms <= 0 or args.expected_version <= 0:
        parser.error("并发和阈值须为正数，并发不得超过请求数")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
