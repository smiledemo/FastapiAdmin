"""Fixed-cardinality, process-local request telemetry."""

from asyncio import CancelledError
from collections import Counter
from contextlib import contextmanager
from time import perf_counter

from app.config.setting import settings

OPERATIONS = ("archive_search", "clause_model", "minutes_model")
BUCKETS = (0.1, 0.25, 0.5, 1, 2, 3, 5, 10, 15, 30, 60)
_counts = Counter()
_buckets = Counter()
_totals = Counter()


def monitoring_enabled():
    return len(settings.HOSPITAL_OPS_TOKEN) >= 32


@contextmanager
def observe(operation):
    if not monitoring_enabled():
        yield
        return
    start = perf_counter()
    outcome = "ok"
    try:
        yield
    except (Exception, CancelledError):
        outcome = "error"
        raise
    finally:
        duration = perf_counter() - start
        _counts[operation, outcome] += 1
        _totals[operation, outcome] += duration
        for boundary in BUCKETS:
            if duration <= boundary:
                _buckets[operation, outcome, boundary] += 1


def observations():
    name = "hospital_operation_duration_seconds"
    yield f"# TYPE {name} histogram"
    for operation in OPERATIONS:
        for outcome in ("ok", "error"):
            labels = f'operation="{operation}",outcome="{outcome}"'
            for boundary in BUCKETS:
                yield f'{name}_bucket{{{labels},le="{boundary}"}} {_buckets[operation, outcome, boundary]}'
            count = _counts[operation, outcome]
            yield f'{name}_bucket{{{labels},le="+Inf"}} {count}'
            yield f"{name}_count{{{labels}}} {count}"
            yield f"{name}_sum{{{labels}}} {_totals[operation, outcome]:.6f}"
