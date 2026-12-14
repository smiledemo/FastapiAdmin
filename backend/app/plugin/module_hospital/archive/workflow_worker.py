"""Deliver idempotent in-app reminders and expire pending archive approvals."""

import asyncio
from datetime import timedelta

from sqlalchemy import String, and_, cast, literal, or_, select
from sqlalchemy.exc import ProgrammingError

from app.api.v1.module_platform.tenant.model import TenantModel
from app.core.database import async_db_session
from app.core.logger import logger

from ..access import active_hospital, utcnow
from ..model import Audit, Resource
from .cleanup import cleanup_expired
from .custody import hospital_date, review_due_date
from .custody_model import ArchiveCustody
from .model import Archive, ArchiveApproval, ArchiveNotice, ArchiveVersion
from .storage import S3Storage
from .workflow import add_notice, finish_approval


def notice_exists(version, kind, event_key=None, recipient=None):
    query = select(ArchiveNotice.id).where(
        ArchiveNotice.tenant_id == version.tenant_id,
        ArchiveNotice.version_id == version.id,
        ArchiveNotice.kind == kind,
    )
    if event_key is not None:
        query = query.where(ArchiveNotice.event_key == event_key)
    if recipient is not None:
        query = query.where(ArchiveNotice.recipient_id == recipient)
    return query.exists()


async def approval_reminders(db, now, limit):
    next_day = now + timedelta(days=1)
    key = literal("a:") + cast(ArchiveApproval.id, String) + ":review_due"
    rows = (
        await db.execute(
            select(ArchiveVersion, ArchiveApproval)
            .join(ArchiveApproval, and_(ArchiveApproval.version_id == ArchiveVersion.id, ArchiveApproval.tenant_id == ArchiveVersion.tenant_id))
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .join(TenantModel, TenantModel.id == ArchiveVersion.tenant_id)
            .where(
                active_hospital(now),
                Resource.state == "draft",
                ArchiveApproval.status == "pending",
                ArchiveApproval.due_at <= next_day,
                or_(ArchiveApproval.due_at <= now, ~notice_exists(ArchiveVersion, "review_due", key, ArchiveApproval.active_reviewer_id)),
            )
            .order_by(ArchiveApproval.due_at, ArchiveApproval.id)
            .limit(limit)
            .with_for_update(of=ArchiveVersion, skip_locked=True)
        )
    ).all()
    processed = 0
    for version, approval in rows:
        await db.refresh(approval)
        if approval.status != "pending":
            continue
        if approval.due_at <= now:
            finish_approval(approval, "expired", None, "审核期限届满", now)
            version.workflow_revision += 1
            db.add(
                Audit(
                    tenant_id=version.tenant_id,
                    actor_id=None,
                    action="archive.approval.expire",
                    target_id=version.id,
                    details={"approval_id": approval.id, "revision": version.workflow_revision},
                    occurred_at=now,
                )
            )
            add_notice(db, version, "expired", f"a:{approval.id}:expired", [approval.submitted_by], now=now)
        else:
            event_key = f"a:{approval.id}:review_due"
            if await db.scalar(select(notice_exists(version, "review_due", event_key, approval.active_reviewer_id))):
                continue
            add_notice(db, version, "review_due", event_key, [approval.active_reviewer_id], now=now)
        processed += 1
    return processed


async def validity_reminders(db, now, limit):
    today = hospital_date(now)
    due = review_due_date(ArchiveVersion)
    key = literal("v:") + cast(ArchiveVersion.id, String) + ":"
    initial_cycle = due == ArchiveVersion.valid_until
    upcoming = "validity_due"
    expired = "validity_expired"

    def unsent(kind):
        return or_(
            and_(initial_cycle, ~notice_exists(ArchiveVersion, kind, key + kind)),
            and_(~initial_cycle, ~notice_exists(ArchiveVersion, kind, key + kind + ":" + cast(due, String))),
        )

    rows = (
        await db.execute(
            select(Archive, ArchiveVersion, due.label("due_on"))
            .join(ArchiveVersion, and_(ArchiveVersion.id == Archive.current_version_id, ArchiveVersion.tenant_id == Archive.tenant_id))
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .join(TenantModel, TenantModel.id == Archive.tenant_id)
            .where(
                active_hospital(now),
                Resource.state.in_(("published", "frozen")),
                or_(
                    and_(due < today, unsent(expired)),
                    and_(due.between(today, today + timedelta(days=30)), unsent(upcoming)),
                ),
            )
            .order_by(due, ArchiveVersion.id)
            .limit(limit)
            .with_for_update(of=Archive, skip_locked=True)
        )
    ).all()
    processed = 0
    for archive, version, expected in rows:
        actual = await db.scalar(
            select(due)
            .join(Archive, and_(Archive.tenant_id == ArchiveVersion.tenant_id, Archive.current_version_id == ArchiveVersion.id))
            .where(Archive.id == archive.id, ArchiveVersion.id == version.id)
        )
        if actual != expected:
            continue
        kind = expired if actual < today else upcoming
        event_key = f"v:{version.id}:{kind}" + (f":{actual}" if actual != version.valid_until else "")
        if await db.scalar(select(notice_exists(version, kind, event_key))):
            continue
        add_notice(db, version, kind, event_key, [version.responsible_user_id or version.created_by], now=now)
        processed += 1
    return processed


async def loan_reminders(db, now, limit):
    today = hospital_date(now)
    key = literal("c:") + cast(ArchiveCustody.id, String) + ":"
    upcoming = "loan_due"
    overdue = "loan_overdue"
    rows = (
        await db.execute(
            select(ArchiveVersion, ArchiveCustody)
            .join(ArchiveCustody, and_(ArchiveCustody.tenant_id == ArchiveVersion.tenant_id, ArchiveCustody.version_id == ArchiveVersion.id))
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .join(TenantModel, TenantModel.id == ArchiveVersion.tenant_id)
            .where(
                active_hospital(now),
                Resource.state.in_(("published", "frozen")),
                ArchiveCustody.kind == "loan",
                or_(
                    and_(ArchiveCustody.status.in_(("pending", "approved")), ArchiveCustody.due_on < today),
                    and_(
                        ArchiveCustody.status == "active",
                        or_(
                            and_(ArchiveCustody.due_on < today, ~notice_exists(ArchiveVersion, overdue, key + overdue)),
                            and_(ArchiveCustody.due_on.between(today, today + timedelta(days=1)), ~notice_exists(ArchiveVersion, upcoming, key + upcoming)),
                        ),
                    ),
                ),
            )
            .order_by(ArchiveCustody.due_on, ArchiveCustody.id)
            .limit(limit)
            .with_for_update(of=ArchiveVersion, skip_locked=True)
        )
    ).all()
    processed = 0
    for version, loan in rows:
        await db.refresh(loan)
        if loan.status in ("pending", "approved") and loan.due_on < today:
            loan.status = "cancelled"
            loan.closed_at = now
            loan.revision += 1
            db.add(
                Audit(
                    tenant_id=loan.tenant_id,
                    actor_id=None,
                    action="archive.custody.expire",
                    target_id=loan.id,
                    details={"version_id": version.id, "kind": "loan", "revision": loan.revision, "result": "cancelled"},
                    occurred_at=now,
                )
            )
            add_notice(db, version, "loan_expired", f"c:{loan.id}:expired", [loan.requested_by, loan.reviewer_id], now=now)
            processed += 1
            continue
        if loan.status != "active":
            continue
        kind = overdue if loan.due_on < today else upcoming
        event_key = f"c:{loan.id}:{kind}"
        if await db.scalar(select(notice_exists(version, kind, event_key))):
            continue
        add_notice(db, version, kind, event_key, [loan.requested_by, loan.reviewer_id], now=now)
        processed += 1
    return processed


async def sweep_workflow(sessions, *, now=None, limit=100):
    now = now or utcnow()
    # Separate transactions keep approval expiry out of archive-pointer lock ordering.
    async with sessions.begin() as db:
        approvals = await approval_reminders(db, now, limit)
    async with sessions.begin() as db:
        validity = await validity_reminders(db, now, limit)
    async with sessions.begin() as db:
        loans = await loan_reminders(db, now, limit)
    return approvals + validity + loans


async def archive_workflow_loop():
    storage = S3Storage()
    while True:
        try:
            await sweep_workflow(async_db_session)
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("档案审批提醒数据库错误 ({})", type(exc.orig).__name__)
        except Exception as exc:
            logger.warning("档案审批提醒执行失败 ({})", type(exc).__name__)
        try:
            async with async_db_session.begin() as db:
                await cleanup_expired(db, storage)
        except Exception as exc:
            logger.warning("档案临时对象清理失败 ({})", type(exc).__name__)
        await asyncio.sleep(60)
