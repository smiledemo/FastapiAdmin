from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, false, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from .identity_model import HospitalIdentity
from .model import Appointment, Campus, Grant, HospitalRole, Organisation, Resource, ResourceCampus

MANAGE = "foundation:manage"
AUDIT = "foundation:audit"
ASSESS_STANDARD = "assessment:standard"
INVENTORY_EDIT = "integration:inventory_edit"
INVENTORY_REVIEW = "integration:inventory_review"
READ_AUTH_REQUEST = "integration:read_auth_request"
READ_AUTH_REVIEW = "integration:read_auth_review"
COLLECTOR_RUN = "integration:collector_run"
QUALITY_RUN = "integration:quality_run"
QUALITY_RULES = "integration:quality_rules"
QUALITY_FINDINGS = "integration:quality_findings"
RELEASE_REVIEW = "integration:release_review"
SUBMISSION_OPERATE = "integration:submission_operate"
SUBMISSION_REVIEW = "integration:submission_review"
MANAGEMENT_ACTIONS = frozenset({
    MANAGE, AUDIT, ASSESS_STANDARD, INVENTORY_EDIT, INVENTORY_REVIEW,
    READ_AUTH_REQUEST, READ_AUTH_REVIEW, COLLECTOR_RUN, QUALITY_RUN, QUALITY_RULES, QUALITY_FINDINGS, RELEASE_REVIEW,
    SUBMISSION_OPERATE, SUBMISSION_REVIEW,
})
ASSESS_MANAGE = "assessment:manage"
ASSESS_REVIEW_ROUND = "assessment:review_round"
MEETING_MANAGE = "meeting:manage"
MEETING_TRANSCRIBE = "meeting:transcribe"
METRIC_DEFINE = "metric:define"
METRIC_REVIEW = "metric:review"
METRIC_PUBLISH = "metric:publish"
METRIC_COLLECT = "metric:collect"
METRIC_REPORT = "metric:report"
METRIC_BATCH_REVIEW = "metric:batch_review"
METRIC_RUN = "metric:run"
METRIC_DETAIL = "metric:detail"
METRIC_EXPORT = "metric:export"
CUSTODY = "archive:custody"
NAVIGATION_ROLE = "hospital_workspace"
REQUESTABLE_ARCHIVE_ACTIONS = frozenset({"archive:download", "archive:print"})
BUSINESS_ACTIONS = frozenset(
    {
        "archive:view",
        CUSTODY,
        "archive:search",
        "archive:preview",
        "archive:edit",
        "archive:approve",
        "archive:watermark_approve",
        "archive:publish",
        "archive:archive",
        "archive:void",
        "archive:download",
        "archive:print",
        "archive:export",
        ASSESS_MANAGE,
        ASSESS_REVIEW_ROUND,
        "assessment:view",
        "assessment:edit",
        MEETING_MANAGE,
        "meeting:view",
        "meeting:attend",
        "meeting:record",
        MEETING_TRANSCRIBE,
        "metric:summary",
        METRIC_DEFINE,
        METRIC_REVIEW,
        METRIC_PUBLISH,
        METRIC_COLLECT,
        METRIC_REPORT,
        METRIC_BATCH_REVIEW,
        METRIC_RUN,
        METRIC_DETAIL,
        METRIC_EXPORT,
    }
)
FIELD_STRATEGIES = {
    "summary": frozenset({"period", "department", "count", "numerator", "denominator", "value"}),
    "masked": frozenset({"reference", "period", "campus", "department", "numerator", "denominator", "value"}),
}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def active_hospital(now: datetime):
    return and_(
        TenantModel.id > 1,
        TenantModel.status == 0,
        TenantModel.is_deleted.is_(False),
        or_(TenantModel.start_time.is_(None), TenantModel.start_time <= now),
        or_(TenantModel.end_time.is_(None), TenantModel.end_time > now),
    )


@dataclass(frozen=True)
class HospitalAccessService:
    db: AsyncSession
    tenant_id: int
    user_id: int

    async def grants(self, action: str) -> list[Grant]:
        if action not in BUSINESS_ACTIONS | MANAGEMENT_ACTIONS:
            return []
        now = utcnow()
        active_campus = select(Campus.id).where(
            Campus.tenant_id == self.tenant_id,
            Campus.active.is_(True),
        )
        active_department = (
            select(DeptModel.id)
            .join(Organisation, Organisation.dept_id == DeptModel.id)
            .where(DeptModel.tenant_id == self.tenant_id, Organisation.tenant_id == self.tenant_id, DeptModel.status == 0, DeptModel.is_deleted.is_(False))
        )
        active_appointment = select(Appointment.id).where(
            Appointment.tenant_id == self.tenant_id,
            Appointment.user_id == self.user_id,
            Appointment.dept_id.in_(active_department),
            or_(Appointment.campus_id.is_(None), Appointment.campus_id.in_(active_campus)),
            Appointment.starts_at <= now,
            or_(Appointment.ends_at.is_(None), Appointment.ends_at > now),
            Appointment.revoked_at.is_(None),
            or_(Grant.scope != "department", Appointment.dept_id == Grant.scope_id),
            or_(Grant.scope != "campus", Appointment.campus_id == Grant.scope_id),
        ).correlate(Grant)
        limited_allow = and_(Grant.scope == "resource", Grant.scope_id.is_not(None), Grant.ends_at.is_not(None))
        bound_identity = select(HospitalIdentity.id).where(
            HospitalIdentity.tenant_id == self.tenant_id,
            HospitalIdentity.user_id == self.user_id,
        )
        expert = bound_identity.where(HospitalIdentity.kind == "expert").exists()
        revoked = bound_identity.where(HospitalIdentity.revoked_at.is_not(None)).exists()
        rows = await self.db.execute(
            select(Grant, HospitalRole.actions)
            .join(HospitalRole, HospitalRole.id == Grant.role_id)
            .join(UserModel, UserModel.id == Grant.user_id)
            .join(TenantModel, TenantModel.id == Grant.tenant_id)
            .where(
                Grant.tenant_id == self.tenant_id,
                HospitalRole.tenant_id == self.tenant_id,
                UserModel.tenant_id == self.tenant_id,
                UserModel.id == self.user_id,
                UserModel.status == 0,
                UserModel.is_deleted.is_(False),
                active_hospital(now),
                ~revoked,
                Grant.starts_at <= now,
                or_(Grant.ends_at.is_(None), Grant.ends_at > now),
                Grant.revoked_at.is_(None),
                or_(Grant.action.is_(None), Grant.action == action),
                or_(Grant.appointment_id.is_(None), Grant.appointment_id.in_(active_appointment)),
                or_(
                    Grant.effect == "deny",
                    and_(
                        Grant.effect == "allow",
                        or_(~expert, HospitalRole.code == "external_expert"),
                        Grant.max_classification.between(0, 2),
                        or_(Grant.action.is_(None), limited_allow),
                        or_(Grant.max_classification < 2, limited_allow),
                        or_(HospitalRole.code != "external_expert", limited_allow),
                        or_(Grant.scope != "department", Grant.scope_id.in_(active_department)),
                        or_(Grant.scope != "campus", Grant.scope_id.in_(active_campus)),
                    ),
                ),
            )
            .execution_options(populate_existing=True)
        )
        return [grant for grant, actions in rows if action in actions]

    async def can_manage(self, action: str) -> bool:
        if action not in MANAGEMENT_ACTIONS:
            return False
        grants = [grant for grant in await self.grants(action) if grant.scope == "hospital" and grant.scope_id is None]
        return any(g.effect == "allow" for g in grants) and not any(g.effect == "deny" for g in grants)

    async def scope_query(self, action: str, *, include_archived_base: bool = False, include_voided: bool = False):
        """Return a predicate for queries rooted on Resource, including counts and details."""
        if action not in BUSINESS_ACTIONS:
            return false()
        module = action.split(":", 1)[0]
        scope_columns = {"department": Resource.owner_dept_id, "resource": Resource.id}
        allows, denies = [], []
        archive_view = None
        for grant in await self.grants(action):
            if grant.scope == "hospital" and grant.scope_id is None:
                scope = true()
            elif grant.scope == "campus" and grant.scope_id is not None:
                scope = or_(
                    and_(Resource.campus_id.is_not(None), Resource.campus_id == grant.scope_id),
                    select(ResourceCampus.id)
                    .where(
                        ResourceCampus.tenant_id == Resource.tenant_id,
                        ResourceCampus.resource_id == Resource.id,
                        ResourceCampus.campus_id == grant.scope_id,
                    )
                    .correlate(Resource)
                    .exists(),
                )
            elif grant.scope in scope_columns and grant.scope_id is not None:
                # A missing optional scope is not a match, including inside a negated deny predicate.
                column = scope_columns[grant.scope]
                scope = and_(column.is_not(None), column == grant.scope_id)
            else:
                continue
            if grant.effect == "allow":
                if grant.action in REQUESTABLE_ARCHIVE_ACTIONS:
                    if archive_view is None:
                        archive_view = await self.scope_query("archive:view")
                    scope = and_(scope, archive_view)
                allows.append(and_(scope, Resource.classification <= grant.max_classification))
            elif grant.effect == "deny":
                denies.append(scope)
        if action.endswith(":edit"):
            allowed_states = ("draft", "published")
            if action == "archive:edit" and include_archived_base:
                allowed_states += ("frozen",)
        elif action.endswith((":download", ":print", ":export")) or action in {"archive:search", "archive:watermark_approve", CUSTODY}:
            allowed_states = ("published", "frozen")
        else:
            allowed_states = ("draft", "published", "frozen")
        if include_voided and action in {CUSTODY, "archive:view", "archive:export"}:
            allowed_states += ("voided",)
        return and_(
            Resource.tenant_id == self.tenant_id,
            Resource.owner_dept_id.in_(
                select(DeptModel.id)
                .join(Organisation, Organisation.dept_id == DeptModel.id)
                .where(DeptModel.tenant_id == self.tenant_id, Organisation.tenant_id == self.tenant_id)
            ),
            or_(
                Resource.campus_id.is_(None),
                Resource.campus_id.in_(select(Campus.id).where(Campus.tenant_id == self.tenant_id)),
            ),
            Resource.kind == module,
            Resource.state.in_(allowed_states),
            Resource.classification.between(0, 2),
            or_(false(), *allows),
            not_(or_(false(), *denies)),
        )

    async def batch_authorize(self, action: str, resource_ids: list[int]) -> set[int]:
        if not resource_ids:
            return set()
        return set(await self.db.scalars(select(Resource.id).where(Resource.id.in_(resource_ids), await self.scope_query(action))))

    async def authorize(self, action: str, resource_id: int) -> bool:
        return resource_id in await self.batch_authorize(action, [resource_id])

    async def field_policy(self, action: str, resource_id: int) -> frozenset[str]:
        if not await self.authorize(action, resource_id):
            return frozenset()
        if action == "metric:summary":
            return FIELD_STRATEGIES["summary"]
        if action in {METRIC_DETAIL, METRIC_EXPORT}:
            return FIELD_STRATEGIES["masked"]
        return frozenset()
