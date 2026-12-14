"""Validate dependencies and resource reservations without choosing a schedule."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from unicodedata import normalize


@dataclass(frozen=True)
class Slot:
    resource_key: str
    task_key: str
    campus_id: int | None
    start: datetime
    end: datetime
    plan: object
    external: bool = False


def venue_key(site):
    name = " ".join(normalize("NFKC", site.name).casefold().split())
    return f"venue:{site.campus_id}:{sha256(name.encode()).hexdigest()}"


def covered(windows, start, end):
    cursor = start
    for window in sorted(windows, key=lambda row: row.start):
        if window.start > cursor:
            break
        cursor = max(cursor, window.end)
        if end <= cursor:
            return True
    return False


def validate_plan(plan):
    sites = {site.key: site for site in plan.sites}
    tasks = {task.key: task for task in plan.tasks}
    availability = {row.user_id: row.windows for row in plan.availability}
    conflicts, slots = [], []
    occupied_venues = set()
    for site in plan.sites:
        key = venue_key(site)
        if key in occupied_venues:
            conflicts.append({"code": "duplicate_venue", "site": site.key})
        occupied_venues.add(key)
    graph = TopologicalSorter()
    for task in plan.tasks:
        graph.add(task.key, *(value for value in task.predecessors if value in tasks))
        for key in task.predecessors:
            if key not in tasks:
                conflicts.append({"code": "unknown_predecessor", "task": task.key, "other_task": key})
        site = sites.get(task.site)
        if task.site and not site:
            conflicts.append({"code": "unknown_venue", "task": task.key})
        if task.start is None:
            continue
        end = task.start + timedelta(minutes=task.minutes)
        for key in task.predecessors:
            previous = tasks.get(key)
            if previous and (previous.start is None or previous.start + timedelta(minutes=previous.minutes) > task.start):
                conflicts.append({"code": "dependency_time", "task": task.key, "other_task": key})
        if not task.staff:
            conflicts.append({"code": "missing_person", "task": task.key})
        if any(row.mode == "onsite" for row in task.staff) and not site:
            conflicts.append({"code": "missing_venue", "task": task.key})
        if site:
            if site.windows and not covered(site.windows, task.start, end):
                conflicts.append({"code": "venue_window", "task": task.key, "site": site.key})
            slots.append(Slot(venue_key(site), task.key, site.campus_id, task.start, end, plan))
        for row in task.staff:
            windows = availability.get(row.user_id)
            if windows and not covered(windows, task.start, end):
                conflicts.append({"code": "person_window", "task": task.key, "person_id": row.user_id})
            campus = site.campus_id if site and row.mode == "onsite" else None
            slots.append(Slot(f"user:{row.user_id}", task.key, campus, task.start, end, plan))
    try:
        order = list(graph.static_order())
    except CycleError as exc:
        conflicts.append({"code": "cycle", "tasks": exc.args[1]})
        order = list(tasks)
    return conflicts, slots, order


def travel_minutes(plan, departure, arrival):
    return next((row.minutes for row in plan.travel if row.from_campus == departure and row.to_campus == arrival), plan.default_travel_minutes)


def resource_conflicts(slots):
    grouped = defaultdict(list)
    for slot in slots:
        grouped[slot.resource_key].append(slot)
    conflicts = []
    for resource_key, rows in grouped.items():
        rows.sort(key=lambda row: (row.start, row.end, row.task_key))
        is_person = resource_key.startswith("user:")
        for index, a in enumerate(rows):
            for b in rows[index + 1 :]:
                if b.start >= a.end:
                    break
                if not (a.external and b.external):
                    conflicts.append(slot_issue("person_overlap" if is_person else "venue_overlap", a, b))
        if not is_person:
            continue
        onsite = [slot for slot in rows if slot.campus_id is not None]
        for a, b in zip(onsite[:-1], onsite[1:], strict=True):
            if a.campus_id == b.campus_id or a.end > b.start:
                continue
            remote = [slot for slot in rows if slot.campus_id is None and slot.end > a.end and slot.start < b.start]
            local_remote = next((slot for slot in remote if not slot.external), None)
            if a.external and b.external and not local_remote:
                continue
            limit = max(travel_minutes(row.plan, a.campus_id, b.campus_id) for row in (a, b))
            # A remote commitment can consume a gap between two site visits.
            cursor, available = a.end, timedelta()
            for slot in remote:
                available = max(available, max(timedelta(), slot.start - cursor))
                cursor = max(cursor, slot.end)
            available = max(available, b.start - cursor)
            if available < timedelta(minutes=limit):
                primary, other = (local_remote, a) if a.external and b.external else (a, b)
                conflicts.append(dict(slot_issue("travel", primary, other), required_minutes=limit))
    return conflicts


def slot_issue(code, a, b):
    current, other = (b, a) if a.external else (a, b)
    result = {"code": code, "task": current.task_key, "other_task": None if other.external else other.task_key, "external": other.external}
    if current.resource_key.startswith("user:"):
        result["person_id"] = int(current.resource_key.removeprefix("user:"))
    return result
