"""Checks used before staging and by the normal archive publication workflow."""

from sqlalchemy import select

from ...access import HospitalAccessService
from .model import ArchiveMigrationEntry
from .schema import PROBED_ACTIONS


async def migration_entry(db, tenant_id, version_id):
    return await db.scalar(select(ArchiveMigrationEntry).where(
        ArchiveMigrationEntry.tenant_id == tenant_id, ArchiveMigrationEntry.version_id == version_id,
    ))


async def access_mismatches(db, tenant_id, resource_id, expected, *, draft=False):
    actions = ("view", "preview") if draft else PROBED_ACTIONS
    issues = []
    for probe in expected["access"]:
        access = HospitalAccessService(db, tenant_id, probe["user_id"])
        can_view = await access.authorize("archive:view", resource_id)
        for action in actions:
            actual = can_view and (action == "view" or await access.authorize(f"archive:{action}", resource_id))
            wanted = action in probe["allow"]
            if actual != wanted:
                issues.append({"check": "access", "user_id": probe["user_id"], "action": action, "expected": wanted, "actual": actual})
    return issues
