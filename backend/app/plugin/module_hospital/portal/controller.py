from fastapi import APIRouter
from sqlalchemy import select

from ..access import (
    ASSESS_STANDARD,
    COLLECTOR_RUN,
    INVENTORY_EDIT,
    INVENTORY_REVIEW,
    MANAGE,
    QUALITY_FINDINGS,
    QUALITY_RULES,
    QUALITY_RUN,
    READ_AUTH_REQUEST,
    READ_AUTH_REVIEW,
    RELEASE_REVIEW,
    SUBMISSION_OPERATE,
    SUBMISSION_REVIEW,
)
from ..archive.controller import Storage, private_result
from ..archive.model import ArchiveNotice, ArchiveVersion
from ..archive.service import ArchiveService
from ..assessment.model import AssessmentReminder, Standard
from ..assessment.personal_model import KnowledgeFavorite, KnowledgeSavedSearch, KnowledgeSubscription
from ..assessment.schema import ACCREDITATION, INSPECTION
from ..assessment.service import AssessmentService
from ..controller import Service
from ..meeting.decision_model import DecisionNotice
from ..meeting.schedule_model import FieldScheduleNotice
from ..meeting.service import MeetingService
from ..metric.service import MetricService
from ..model import Resource
from ..report.model import HospitalReport

PortalRouter = APIRouter(prefix="/portal", tags=["医院门户"])


@PortalRouter.get("/modules")
async def modules(service: Service, storage: Storage):
    context = (service.db, service.tenant_id, service.user_id)
    archives = ArchiveService(*context)
    assessment = AssessmentService(*context, storage)
    meeting = MeetingService(*context, storage)
    metrics = MetricService(*context)

    archive_scope = await service.scope_query("archive:view")
    archive_options = await archives.intake_options()
    visible_archive = await service.db.scalar(select(Resource.id).where(archive_scope).limit(1))
    visible_report = await service.db.scalar(
        select(HospitalReport.id)
        .join(ArchiveVersion, (ArchiveVersion.tenant_id == HospitalReport.tenant_id) & (ArchiveVersion.id == HospitalReport.version_id))
        .join(Resource, Resource.id == ArchiveVersion.resource_id)
        .where(HospitalReport.tenant_id == service.tenant_id, archive_scope)
        .limit(1)
    )
    project_types = set(await service.db.scalars(
        assessment.project_rows().with_only_columns(Standard.business_type).where(await service.scope_query("assessment:view")).distinct()
    ))
    can_setup_assessments = bool(await assessment.setup_grants()) or await service.can_manage(ASSESS_STANDARD)
    visible_meeting = await service.db.scalar((await meeting.visible_meetings()).with_only_columns(Resource.id).limit(1))
    metric_scope = await metrics.visibility(await metrics.staff_scope())
    visible_metric = await service.db.scalar(metrics.definitions().with_only_columns(Resource.id).where(metric_scope).limit(1))

    def own_inbox(model, recipient):
        return select(model.id).where(model.tenant_id == service.tenant_id, recipient == service.user_id).exists()

    def assessment_inbox(business_type):
        return assessment.reminder_query(business_type).with_only_columns(AssessmentReminder.id).exists()

    archive_inbox, inspection_inbox, accreditation_inbox, meetings_inbox, personal_knowledge = (
        await service.db.execute(select(
            own_inbox(ArchiveNotice, ArchiveNotice.recipient_id),
            assessment_inbox(INSPECTION),
            assessment_inbox(ACCREDITATION),
            own_inbox(DecisionNotice, DecisionNotice.recipient_id) | own_inbox(FieldScheduleNotice, FieldScheduleNotice.user_id),
            own_inbox(KnowledgeFavorite, KnowledgeFavorite.user_id)
            | own_inbox(KnowledgeSubscription, KnowledgeSubscription.user_id)
            | own_inbox(KnowledgeSavedSearch, KnowledgeSavedSearch.user_id),
        ))
    ).one()

    edit = await service.can_manage(INVENTORY_EDIT)
    inventory = edit or await service.can_manage(INVENTORY_REVIEW)
    review = await service.can_manage(RELEASE_REVIEW)
    standards = inventory or review
    submissions = await service.can_manage(SUBMISSION_OPERATE) or await service.can_manage(SUBMISSION_REVIEW)
    quality_run = await service.can_manage(QUALITY_RUN)
    quality_rules = await service.can_manage(QUALITY_RULES)
    return private_result({
        "archive": bool(visible_archive or archive_options["can_create"] or await service.can_manage(MANAGE)),
        "scan": archive_options["can_create"],
        "knowledge": bool(project_types or personal_knowledge),
        "inspection": INSPECTION in project_types or can_setup_assessments,
        "accreditation": ACCREDITATION in project_types or can_setup_assessments,
        "meetings": bool(visible_meeting or await meeting.setup_grants()),
        "metrics": bool(visible_metric or await metrics.setup_grants()),
        "reports": bool(visible_report or archive_options["can_create"]),
        "inventory": inventory,
        "standardLibrary": standards,
        "standardEdit": edit,
        "releaseReview": review,
        "standardEffective": standards,
        "standardWarehouse": standards and quality_run,
        "collection": await service.can_manage(COLLECTOR_RUN),
        "quality": quality_run or quality_rules,
        "qualityRun": quality_run,
        "qualityRules": quality_rules,
        "qualityFindings": quality_run and await service.can_manage(QUALITY_FINDINGS),
        "standardSubmissions": submissions,
        "standardRemediation": submissions,
        "readAuthorization": await service.can_manage(READ_AUTH_REQUEST) or await service.can_manage(READ_AUTH_REVIEW),
        "archive_inbox": archive_inbox,
        "inspection_inbox": inspection_inbox,
        "accreditation_inbox": accreditation_inbox,
        "meetings_inbox": meetings_inbox,
    })
