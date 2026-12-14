"""Shared restrictions for archive mutations while disposition is pending."""

from fastapi import HTTPException
from sqlalchemy import select

from .disposition_model import ArchiveDisposition


def dispositions(tenant_id):
    return select(ArchiveDisposition.id).where(ArchiveDisposition.tenant_id == tenant_id).correlate_except(ArchiveDisposition)


def active_hold(tenant_id, archive_id):
    return dispositions(tenant_id).where(ArchiveDisposition.archive_id == archive_id, ArchiveDisposition.status == "held").exists()


def open_disposition(tenant_id, version_id):
    return dispositions(tenant_id).where(ArchiveDisposition.version_id == version_id, ArchiveDisposition.status.in_(("pending", "approved"))).exists()


def approved_destruction(tenant_id, version_id):
    return dispositions(tenant_id).where(
        ArchiveDisposition.version_id == version_id, ArchiveDisposition.kind == "destroy", ArchiveDisposition.status == "approved",
    ).exists()


def approved_disposition(tenant_id, version_id):
    return dispositions(tenant_id).where(ArchiveDisposition.version_id == version_id, ArchiveDisposition.status == "approved").exists()


async def require_unheld(db, tenant_id, archive_id):
    if await db.scalar(select(active_hold(tenant_id, archive_id))):
        raise HTTPException(409, "档案存在未解除的暂停处置记录")
