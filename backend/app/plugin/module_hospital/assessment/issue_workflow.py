"""Shared assignment and review transitions for hospital remediation issues."""

from ..access import utcnow
from ..archive.custody import hospital_date
from ..service import public

ASSIGNEE_ACTIONS = {"assigned": ["start", "submit"], "in_progress": ["submit"], "pending_review": ["withdraw"]}
NEXT_STATUS = {"start": "in_progress", "submit": "pending_review", "withdraw": "in_progress", "return": "in_progress", "close": "closed"}


def issue_data(row):
    return dict(
        public(row, "id", "item_id", "kind", "title", "finding", "measure", "assignee_id", "reviewer_id", "due_on", "status", "revision", "attempt", "closed_at"),
        overdue=row.status != "closed" and row.due_on < hospital_date(utcnow()),
    )


def issue_actions(issue, user_id, can_edit=True):
    if not can_edit:
        return []
    if user_id == issue.assignee_id:
        return ASSIGNEE_ACTIONS.get(issue.status, [])
    if user_id == issue.reviewer_id and issue.status == "pending_review":
        return ["return", "close"]
    return []


def advance_issue(issue, action):
    issue.status = NEXT_STATUS[action]
    if action in ("return", "withdraw"):
        issue.attempt += 1
    if action == "close":
        issue.closed_at = utcnow()
