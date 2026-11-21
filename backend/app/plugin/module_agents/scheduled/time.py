"""Scheduled data is persisted as naive UTC, matching the reference contract."""

from datetime import UTC

from app.utils.datetime_utils import utc_isoformat


def format_utc_datetime(value):
    if value is None:
        return None
    return utc_isoformat(value.replace(tzinfo=UTC) if value.tzinfo is None else value)
