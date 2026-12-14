"""Daily decision reminders and overdue escalation through the in-app inbox."""

import asyncio

from sqlalchemy import case, select
from sqlalchemy.exc import ProgrammingError

from app.core.database import async_db_session
from app.core.logger import logger

from ..access import utcnow
from ..archive.custody import hospital_date
from .decision_model import DecisionTask
from .decision_service import deliver_notices


async def sweep_decisions(sessions, *, today=None):
    today = today or hospital_date(utcnow())
    stage = case((DecisionTask.due_on < today, 2), else_=1)
    async with sessions.begin() as db:
        rows = list(
            await db.scalars(
                select(DecisionTask)
                .where(
                    DecisionTask.status != "closed",
                    DecisionTask.due_on <= today,
                    DecisionTask.last_due_notice < stage,
                )
                .order_by(DecisionTask.due_on, DecisionTask.id)
                .limit(80)
                .with_for_update(skip_locked=True)
            )
        )
        for row in rows:
            handler = row.reviewer_id if row.status == "pending_review" else row.assignee_id
            if row.due_on < today:
                row.last_due_notice = 2
                recipients = {row.assignee_id, row.reviewer_id, row.created_by}
                kind = "overdue"
            else:
                row.last_due_notice = 1
                recipients = {handler}
                kind = "due"
            deliver_notices(db, row, kind, recipients, f"deadline:{row.deadline_cycle}:{kind}")
        return len(rows)


async def meeting_decision_loop():
    while True:
        try:
            await sweep_decisions(async_db_session)
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("会议决议提醒暂不可用 ({})", type(exc.orig).__name__)
        except Exception as exc:
            logger.warning("会议决议提醒暂不可用 ({})", type(exc).__name__)
        await asyncio.sleep(60)
