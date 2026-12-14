from os.path import basename
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import PositiveInt, ValidationError
from starlette.concurrency import run_in_threadpool

from ..access import ASSESS_STANDARD
from ..archive.controller import RequestKey, Storage, private_payload, private_result
from ..archive.search_schema import ArchiveSearchInput
from ..controller import Offset, Service
from .dossier import ClauseQuestion, DossierAction
from .importer import MAX_UPLOAD, parse_standard
from .knowledge import KnowledgeAction, KnowledgeProposal
from .mapping import MappingConfirmation, MappingProposal
from .personal import AssessmentPersonalService
from .personal_schema import KnowledgeSearchInput, KnowledgeSearchSave
from .review_schema import IssueAction, IssueInput, IssueReassign, ItemAction, MetricImport, MetricInput, OfficialMetricInput, RoundDecision, RoundRecall, RoundSubmit
from .rounds import NewRound
from .schema import AssignInput, BusinessType, ConclusionInput, EvidenceDecision, EvidenceInput, ProjectInput, ReminderInput, RequirementInput, StandardInput, StandardRelease, SubstituteInput

AssessmentRouter = APIRouter(prefix="/assessments", tags=["医院巡查与等级评审"])


def workspace(service: Service, storage: Storage):
    return AssessmentPersonalService(service.db, service.tenant_id, service.user_id, storage)


Assessment = Annotated[AssessmentPersonalService, Depends(workspace)]
ProjectPath = "/{business_type}/projects/{project_id}"
RoundPath = ProjectPath + "/rounds/{round_id}"
ItemPath = RoundPath + "/nodes/{node_id}"
PersonalPath = "/personal-knowledge"


@AssessmentRouter.post(PersonalPath + "/search")
async def personal_knowledge_search(request: Request, service: Assessment):
    data = await private_payload(request, KnowledgeSearchInput, 4096)
    return private_result(await service.search_knowledge(data, data.offset))


@AssessmentRouter.get(PersonalPath + "/favorites")
async def personal_favorites(service: Assessment, offset: Offset = 0):
    return private_result(await service.favorites(offset))


@AssessmentRouter.put(PersonalPath + "/favorites/entries/{entry_id}")
async def favorite_knowledge(entry_id: PositiveInt, service: Assessment):
    return private_result(await service.add_favorite(entry_id))


@AssessmentRouter.get(PersonalPath + "/subscriptions")
async def personal_subscriptions(service: Assessment, offset: Offset = 0):
    return private_result(await service.subscriptions(offset))


@AssessmentRouter.put(PersonalPath + "/subscriptions/projects/{project_id}")
async def subscribe_knowledge(project_id: PositiveInt, service: Assessment):
    return private_result(await service.add_subscription(project_id))


@AssessmentRouter.get(PersonalPath + "/updates")
async def subscribed_knowledge(service: Assessment, offset: Offset = 0):
    return private_result(await service.search_knowledge(None, offset, subscription=True))


@AssessmentRouter.get(PersonalPath + "/searches")
async def personal_saved_searches(service: Assessment, offset: Offset = 0):
    return private_result(await service.saved_searches(offset))


@AssessmentRouter.post(PersonalPath + "/searches")
async def save_knowledge_search(request: Request, service: Assessment):
    data = await private_payload(request, KnowledgeSearchSave, 4096)
    return private_result(await service.add_saved_search(data))


@AssessmentRouter.delete(PersonalPath + "/{kind}/{record_id}")
async def remove_knowledge_preference(kind: Literal["favorites", "subscriptions", "searches"], record_id: PositiveInt, service: Assessment):
    return private_result(await service.remove_preference(kind, record_id))


@AssessmentRouter.get("/options")
async def options(service: Assessment):
    return private_result(await service.options())


@AssessmentRouter.get("/{business_type}/standards")
async def standards(business_type: BusinessType, service: Assessment, offset: Offset = 0):
    return private_result(await service.standards(business_type, offset))


@AssessmentRouter.get("/{business_type}/standards/{standard_id}")
async def standard(business_type: BusinessType, standard_id: PositiveInt, service: Assessment):
    return private_result(await service.get_standard(business_type, standard_id))


@AssessmentRouter.post("/{business_type}/standards")
async def import_standard(
    business_type: BusinessType,
    service: Assessment,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form()],
    version: Annotated[str, Form()],
    source_note: Annotated[str, Form()],
):
    await service.require(ASSESS_STANDARD)
    try:
        data = StandardInput(title=title, version=version, source_note=source_note)
    except ValidationError as exc:
        raise HTTPException(422, "请填写标准名称、版本号和来源说明") from exc
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "标准文件超过 12 MB")
    try:
        tree = await run_in_threadpool(parse_standard, raw, business_type)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    filename = basename((file.filename or "上传文件").replace("\\", "/"))[:200]
    return private_result(await service.record_standard(business_type, data, filename, raw, tree))


@AssessmentRouter.post("/{business_type}/standards/{standard_id}/release")
async def release_standard(business_type: BusinessType, standard_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, StandardRelease, 4096)
    return private_result(await service.release_standard(business_type, standard_id, data.reason))


@AssessmentRouter.get("/{business_type}/projects")
async def projects(business_type: BusinessType, service: Assessment, offset: Offset = 0):
    return private_result(await service.projects(business_type, offset))


@AssessmentRouter.post("/{business_type}/projects")
async def create_project(business_type: BusinessType, request: Request, service: Assessment, key: RequestKey):
    data = await private_payload(request, ProjectInput, 4096)
    return private_result(await service.create_project(business_type, data, key))


@AssessmentRouter.get("/{business_type}/projects/{project_id}")
async def project(business_type: BusinessType, project_id: PositiveInt, service: Assessment):
    return private_result(await service.project_detail(business_type, project_id))


@AssessmentRouter.get("/{business_type}/projects/{project_id}/people")
async def people(business_type: BusinessType, project_id: PositiveInt, service: Assessment, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.eligible_people(business_type, project_id, after, keyword.strip()))


@AssessmentRouter.post(ProjectPath + "/rounds")
async def create_round(business_type: BusinessType, project_id: PositiveInt, request: Request, service: Assessment, key: RequestKey):
    data = await private_payload(request, NewRound, 24_576)
    return private_result(await service.create_round(business_type, project_id, data, key))


@AssessmentRouter.get(ProjectPath + "/round-report")
async def round_report(
    business_type: BusinessType, project_id: PositiveInt, service: Assessment,
    round_ids: Annotated[list[PositiveInt], Query(min_length=1, max_length=12)], offset: Offset = 0,
    assessed_only: bool = False,
):
    return private_result(await service.round_report(business_type, project_id, round_ids, offset, assessed_only))


@AssessmentRouter.get(ProjectPath + "/round-scope")
async def round_scope(
    business_type: BusinessType, project_id: PositiveInt, service: Assessment,
    keyword: Annotated[str, Query(max_length=100)] = "", offset: Offset = 0,
):
    return private_result(await service.round_scope(business_type, project_id, keyword.strip(), offset))


@AssessmentRouter.post(ProjectPath + "/standard-mappings")
async def propose_mapping(business_type: BusinessType, project_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, MappingProposal, 65_536)
    return private_result(await service.propose_mapping(business_type, project_id, data))


@AssessmentRouter.get(ProjectPath + "/standard-mappings")
async def mappings(business_type: BusinessType, project_id: PositiveInt, service: Assessment, offset: Offset = 0):
    return private_result(await service.list_mappings(business_type, project_id, offset))


@AssessmentRouter.get(ProjectPath + "/standard-mappings/{mapping_id}")
async def mapping(business_type: BusinessType, project_id: PositiveInt, mapping_id: PositiveInt, service: Assessment):
    return private_result(await service.mapping_detail(business_type, project_id, mapping_id))


@AssessmentRouter.post(ProjectPath + "/standard-mappings/{mapping_id}/confirm")
async def confirm_mapping(
    business_type: BusinessType, project_id: PositiveInt, mapping_id: PositiveInt, request: Request, service: Assessment,
):
    data = await private_payload(request, MappingConfirmation, 4096)
    return private_result(await service.confirm_mapping(business_type, project_id, mapping_id, data))


@AssessmentRouter.get(ProjectPath + "/standard-mappings/{mapping_id}/report")
async def mapped_report(
    business_type: BusinessType, project_id: PositiveInt, mapping_id: PositiveInt,
    left_round_id: PositiveInt, right_round_id: PositiveInt, service: Assessment, offset: Offset = 0,
):
    return private_result(await service.mapped_report(business_type, project_id, mapping_id, left_round_id, right_round_id, offset))


@AssessmentRouter.get(ProjectPath + "/knowledge")
async def knowledge(
    business_type: BusinessType, project_id: PositiveInt, service: Assessment,
    offset: Offset = 0, gallery: bool = True,
):
    return private_result(await service.list_knowledge(business_type, project_id, offset, gallery))


@AssessmentRouter.post(ProjectPath + "/knowledge")
async def propose_knowledge(business_type: BusinessType, project_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, KnowledgeProposal, 4096)
    return private_result(await service.propose_knowledge(business_type, project_id, data))


@AssessmentRouter.post(ProjectPath + "/knowledge/{entry_id}/actions")
async def act_knowledge(
    business_type: BusinessType, project_id: PositiveInt, entry_id: PositiveInt, request: Request, service: Assessment,
):
    data = await private_payload(request, KnowledgeAction, 4096)
    return private_result(await service.act_knowledge(business_type, project_id, entry_id, data))


@AssessmentRouter.get(RoundPath + "/dossier")
async def dossier(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, service: Assessment):
    return private_result(await service.dossier(business_type, project_id, round_id))


@AssessmentRouter.post(RoundPath + "/dossier")
async def act_dossier(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, DossierAction, 4096)
    return private_result(await service.act_dossier(business_type, project_id, round_id, data))


@AssessmentRouter.get(RoundPath + "/dossier/{version_id}/nodes/{node_id}")
async def dossier_version(
    business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt,
    version_id: PositiveInt, node_id: PositiveInt, service: Assessment,
):
    return private_result(await service.dossier_version(business_type, project_id, round_id, version_id, node_id))


@AssessmentRouter.post(ItemPath + "/material-search")
async def clause_material(
    business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt,
    node_id: PositiveInt, request: Request, service: Assessment,
):
    data = await private_payload(request, ArchiveSearchInput, 4096)
    return private_result(await service.clause_material(business_type, project_id, round_id, node_id, data))


@AssessmentRouter.post(ItemPath + "/material-question")
async def clause_question(
    business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt,
    node_id: PositiveInt, request: Request, service: Assessment,
):
    data = await private_payload(request, ClauseQuestion, 4096)
    return private_result(await service.ask_clause(business_type, project_id, round_id, node_id, data))


@AssessmentRouter.get(RoundPath + "/nodes")
async def nodes(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    service: Assessment,
    parent: Annotated[str | None, Query(max_length=80)] = None,
    keyword: Annotated[str, Query(max_length=100)] = "",
    assigned: bool = False,
    gaps: bool = False,
    offset: Offset = 0,
):
    return private_result(await service.nodes(business_type, project_id, round_id, parent, keyword.strip(), assigned, gaps, offset))


@AssessmentRouter.post(RoundPath + "/assign")
async def assign(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, AssignInput, 16_384)
    return private_result(await service.assign(business_type, project_id, round_id, data))


@AssessmentRouter.post(RoundPath + "/remind")
async def remind(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment, key: RequestKey):
    data = await private_payload(request, ReminderInput, 4096)
    return private_result(await service.remind(business_type, project_id, round_id, data, key))


@AssessmentRouter.get(ItemPath)
async def item(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, service: Assessment):
    return private_result(await service.item_detail(business_type, project_id, round_id, node_id))


@AssessmentRouter.post(ItemPath + "/materials")
async def material(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, RequirementInput, 4096)
    return private_result(await service.create_requirement(business_type, project_id, round_id, node_id, data))


@AssessmentRouter.put(ItemPath + "/conclusion")
async def conclusion(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, ConclusionInput, 4096)
    return private_result(await service.save_conclusion(business_type, project_id, round_id, node_id, data))


@AssessmentRouter.post(ItemPath + "/substitute")
async def substitute(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    data = await private_payload(request, SubstituteInput, 4096)
    return private_result(await service.activate_substitute(business_type, project_id, round_id, node_id, data.revision, data.reason))


@AssessmentRouter.get(ItemPath + "/materials/{requirement_id}/suggestions")
async def suggestions(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    requirement_id: PositiveInt,
    service: Assessment,
):
    return private_result(await service.suggestions(business_type, project_id, round_id, node_id, requirement_id))


@AssessmentRouter.post(ItemPath + "/materials/{requirement_id}/evidence")
async def add_evidence(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    requirement_id: PositiveInt,
    request: Request,
    service: Assessment,
    key: RequestKey,
):
    data = await private_payload(request, EvidenceInput, 4096)
    return private_result(await service.add_evidence(business_type, project_id, round_id, node_id, requirement_id, data, key))


@AssessmentRouter.post(ItemPath + "/evidence/{evidence_id}/decision")
async def review_evidence(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    evidence_id: PositiveInt,
    request: Request,
    service: Assessment,
):
    data = await private_payload(request, EvidenceDecision, 4096)
    return private_result(await service.review_evidence(business_type, project_id, round_id, node_id, evidence_id, data.decision))


@AssessmentRouter.get("/{business_type}/reminders")
async def reminders(business_type: BusinessType, service: Assessment, offset: Offset = 0, unread: bool = False):
    return private_result(await service.reminders(business_type, offset, unread))


@AssessmentRouter.post("/{business_type}/reminders/{reminder_id}/read")
async def read_reminder(business_type: BusinessType, reminder_id: PositiveInt, service: Assessment):
    return private_result(await service.read_reminder(business_type, reminder_id))


@AssessmentRouter.get(ItemPath + "/workflow")
async def item_workflow(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, service: Assessment):
    return private_result(await service.item_workflow(business_type, project_id, round_id, node_id))


@AssessmentRouter.post(ItemPath + "/workflow")
async def item_action(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.act_item(business_type, project_id, round_id, node_id, await private_payload(request, ItemAction, 4096)))


@AssessmentRouter.get(ItemPath + "/submissions/{event_id}")
async def item_submission(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    event_id: PositiveInt,
    service: Assessment,
):
    return private_result(await service.item_submission(business_type, project_id, round_id, node_id, event_id))


@AssessmentRouter.get(RoundPath + "/workflow")
async def round_workflow(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, service: Assessment):
    return private_result(await service.round_workflow(business_type, project_id, round_id))


@AssessmentRouter.get("/{business_type}/projects/{project_id}/round-reviewers")
async def round_reviewers(business_type: BusinessType, project_id: PositiveInt, service: Assessment, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.round_reviewers(business_type, project_id, after, keyword.strip()))


@AssessmentRouter.post(RoundPath + "/submit")
async def submit_round(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.submit_round(business_type, project_id, round_id, await private_payload(request, RoundSubmit, 4096)))


@AssessmentRouter.post(RoundPath + "/decision")
async def round_decision(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.decide_round(business_type, project_id, round_id, await private_payload(request, RoundDecision, 4096)))


@AssessmentRouter.post(RoundPath + "/recall")
async def recall_round(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.recall_round(business_type, project_id, round_id, await private_payload(request, RoundRecall, 4096)))


@AssessmentRouter.get(ItemPath + "/metrics")
async def metrics(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, service: Assessment, offset: Offset = 0, history: bool = False):
    return private_result(await service.list_metrics(business_type, project_id, round_id, node_id, offset, history))


@AssessmentRouter.post(ItemPath + "/metrics")
async def add_metric(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.write_metrics(business_type, project_id, round_id, node_id, await private_payload(request, MetricInput, 4096)))


@AssessmentRouter.get(ItemPath + "/metrics/official")
async def official_metrics(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, service: Assessment, before: PositiveInt | None = None):
    return private_result(await service.official_options(business_type, project_id, round_id, node_id, before))


@AssessmentRouter.post(ItemPath + "/metrics/official")
async def link_official_metric(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.link_official(business_type, project_id, round_id, node_id, await private_payload(request, OfficialMetricInput, 4096)))


@AssessmentRouter.post(ItemPath + "/metrics/import")
async def import_metrics(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, request: Request, service: Assessment):
    return private_result(await service.write_metrics(business_type, project_id, round_id, node_id, await private_payload(request, MetricImport, 131072), imported=True))


IssuePath = ItemPath + "/issues/{issue_id}"
IssueStatus = Literal["active", "all", "assigned", "in_progress", "pending_review", "closed"]


@AssessmentRouter.get(RoundPath + "/issues")
async def issues(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    service: Assessment,
    offset: Offset = 0,
    status: IssueStatus = "active",
    mine: bool = False,
    node_id: PositiveInt | None = None,
):
    return private_result(await service.list_issues(business_type, project_id, round_id, offset, status, mine, node_id))


@AssessmentRouter.post(ItemPath + "/issues")
async def dispatch_issue(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    request: Request,
    service: Assessment,
    key: RequestKey,
):
    data = await private_payload(request, IssueInput, 16_384)
    return private_result(await service.dispatch_issue(business_type, project_id, round_id, node_id, data, key))


@AssessmentRouter.get(IssuePath)
async def issue_detail(business_type: BusinessType, project_id: PositiveInt, round_id: PositiveInt, node_id: PositiveInt, issue_id: PositiveInt, service: Assessment):
    return private_result(await service.issue_detail(business_type, project_id, round_id, node_id, issue_id))


@AssessmentRouter.post(IssuePath + "/proofs")
async def attach_proof(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    issue_id: PositiveInt,
    request: Request,
    service: Assessment,
    key: RequestKey,
):
    data = await private_payload(request, EvidenceInput, 4096)
    return private_result(await service.attach_proof(business_type, project_id, round_id, node_id, issue_id, data, key))


@AssessmentRouter.post(IssuePath + "/actions")
async def issue_action(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    issue_id: PositiveInt,
    request: Request,
    service: Assessment,
):
    data = await private_payload(request, IssueAction, 4096)
    return private_result(await service.act_issue(business_type, project_id, round_id, node_id, issue_id, data))


@AssessmentRouter.post(IssuePath + "/reassign")
async def reassign_issue(
    business_type: BusinessType,
    project_id: PositiveInt,
    round_id: PositiveInt,
    node_id: PositiveInt,
    issue_id: PositiveInt,
    request: Request,
    service: Assessment,
):
    data = await private_payload(request, IssueReassign, 4096)
    return private_result(await service.reassign_issue(business_type, project_id, round_id, node_id, issue_id, data))
