from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import PositiveInt

from app.core import dependencies

from ..archive.controller import RequestKey, Storage, private_payload, private_result
from ..controller import Offset, Service
from .decision_schema import DecisionAction, DecisionInput, ReassignDecision, TaskStatus
from .decision_service import MeetingDecisionService
from .field_schema import ClaimPacket, DispatchFollowup, DispatchReply, IssuePacket, RevokePacket
from .field_service import FieldService
from .minutes_schema import ArchiveMinutes, ConfirmMinutes, SaveMinutes, SourceSelection
from .minutes_service import MeetingMinutesService
from .packet_service import PacketService
from .schedule_schema import Key, SaveSchedule, SchedulePlan
from .schedule_service import ScheduleService
from .schema import Attachment, Attendance, CreateMeeting, FieldRecord, MeetingState, RevisePlan, Roster, StateChange
from .service import MeetingService
from .speech_schema import RecordingInput, TranscriptEdit, TranscriptionInput
from .speech_service import MeetingSpeechService

MeetingRouter = APIRouter(prefix="/meetings", tags=["医院会议与现场记录"])


def workspace(service: Service, storage: Storage):
    return MeetingService(service.db, service.tenant_id, service.user_id, storage)


Workspace = Annotated[MeetingService, Depends(workspace)]


@MeetingRouter.get("/options")
async def options(service: Workspace):
    return private_result(await service.options())


@MeetingRouter.get("")
async def meetings(service: Workspace, offset: Offset = 0, status: MeetingState | None = None, mine: bool = False):
    return private_result(await service.list_meetings(offset, status, mine))


@MeetingRouter.post("")
async def create(request: Request, service: Workspace, key: RequestKey):
    return private_result(await service.create_meeting(await private_payload(request, CreateMeeting, 32768), key))


@MeetingRouter.get("/{meeting_id}")
async def detail(meeting_id: PositiveInt, service: Workspace):
    return private_result(await service.detail(meeting_id))


@MeetingRouter.put("/{meeting_id}/plan")
async def plan(meeting_id: PositiveInt, request: Request, service: Workspace):
    return private_result(await service.revise_plan(meeting_id, await private_payload(request, RevisePlan, 32768)))


@MeetingRouter.get("/{meeting_id}/people")
async def people(meeting_id: PositiveInt, service: Workspace, after: Offset = 0, keyword: Annotated[str, Query(max_length=64)] = ""):
    return private_result(await service.eligible_people(meeting_id, after, keyword.strip()))


@MeetingRouter.put("/{meeting_id}/roster")
async def roster(meeting_id: PositiveInt, request: Request, service: Workspace):
    return private_result(await service.replace_roster(meeting_id, await private_payload(request, Roster, 16384)))


@MeetingRouter.post("/{meeting_id}/actions")
async def transition(meeting_id: PositiveInt, request: Request, service: Workspace):
    return private_result(await service.transition(meeting_id, await private_payload(request, StateChange, 4096)))


@MeetingRouter.post("/{meeting_id}/check-in")
async def check_in(meeting_id: PositiveInt, service: Workspace):
    return private_result(await service.check_in(meeting_id))


@MeetingRouter.put("/{meeting_id}/attendance/{user_id}")
async def attendance(meeting_id: PositiveInt, user_id: PositiveInt, request: Request, service: Workspace):
    return private_result(await service.correct_attendance(meeting_id, user_id, await private_payload(request, Attendance, 4096)))


@MeetingRouter.get("/{meeting_id}/attachments")
async def attachments(meeting_id: PositiveInt, service: Workspace, offset: Offset = 0):
    return private_result(await service.list_attachments(meeting_id, offset))


@MeetingRouter.post("/{meeting_id}/attachments")
async def attach(meeting_id: PositiveInt, request: Request, service: Workspace, key: RequestKey):
    return private_result(await service.attach(meeting_id, await private_payload(request, Attachment, 4096), key))


@MeetingRouter.get("/{meeting_id}/records")
async def records(meeting_id: PositiveInt, service: Workspace, offset: Offset = 0):
    return private_result(await service.list_records(meeting_id, offset))


@MeetingRouter.post("/{meeting_id}/records")
async def record(meeting_id: PositiveInt, request: Request, service: Workspace, key: RequestKey):
    return private_result(await service.add_record(meeting_id, await private_payload(request, FieldRecord, 16384), key))


def speech_workspace(service: Service, storage: Storage):
    return MeetingSpeechService(service.db, service.tenant_id, service.user_id, storage)


Speech = Annotated[MeetingSpeechService, Depends(speech_workspace)]
RecordingPath = "/{meeting_id}/recordings"
AudioPath = RecordingPath + "/{recording_id}"


@MeetingRouter.get(RecordingPath)
async def recordings(meeting_id: PositiveInt, service: Speech, offset: Offset = 0):
    return private_result(await service.list_recordings(meeting_id, offset))


@MeetingRouter.post(RecordingPath)
async def begin_recording(meeting_id: PositiveInt, request: Request, service: Speech, key: RequestKey):
    data = await private_payload(request, RecordingInput, 4096)
    return private_result(await service.begin_recording(meeting_id, data, key))


@MeetingRouter.put(AudioPath + "/content")
async def put_audio(meeting_id: PositiveInt, recording_id: PositiveInt, request: Request, service: Speech):
    await service.put_audio(meeting_id, recording_id, request.stream())
    return private_result({"stored": True})


@MeetingRouter.post(AudioPath + "/confirm")
async def confirm_audio(meeting_id: PositiveInt, recording_id: PositiveInt, service: Speech):
    return private_result(await service.confirm_audio(meeting_id, recording_id))


@MeetingRouter.get(AudioPath + "/audio", response_class=Response)
async def play_audio(meeting_id: PositiveInt, recording_id: PositiveInt, service: Speech):
    content, media_type = await service.play(meeting_id, recording_id)
    return Response(content, media_type=media_type, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@MeetingRouter.post(AudioPath + "/jobs")
async def queue_job(meeting_id: PositiveInt, recording_id: PositiveInt, request: Request, service: Speech, key: RequestKey):
    data = await private_payload(request, TranscriptionInput, 12288)
    return private_result(await service.queue_job(meeting_id, recording_id, data, key))


@MeetingRouter.get(AudioPath + "/history")
async def transcription_history(meeting_id: PositiveInt, recording_id: PositiveInt, service: Speech, offset: Offset = 0):
    return private_result(await service.history(meeting_id, recording_id, offset))


@MeetingRouter.get(AudioPath + "/versions/{version_id}")
async def read_transcript(meeting_id: PositiveInt, recording_id: PositiveInt, version_id: PositiveInt, service: Speech, offset: Offset = 0):
    return private_result(await service.read_version(meeting_id, recording_id, version_id, offset))


@MeetingRouter.post(AudioPath + "/versions")
async def revise_transcript(meeting_id: PositiveInt, recording_id: PositiveInt, request: Request, service: Speech, key: RequestKey):
    data = await private_payload(request, TranscriptEdit, 2_500_000)
    return private_result(await service.revise_transcript(meeting_id, recording_id, data, key))


def minutes_workspace(service: Service, storage: Storage):
    return MeetingMinutesService(service.db, service.tenant_id, service.user_id, storage)


Minutes = Annotated[MeetingMinutesService, Depends(minutes_workspace)]
MinutesPath = "/{meeting_id}/minutes"
MinutesVersionPath = MinutesPath + "/versions/{minute_id}"


@MeetingRouter.get(MinutesPath)
async def minutes(meeting_id: PositiveInt, service: Minutes, offset: Offset = 0):
    return private_result(await service.list_minutes(meeting_id, offset))


@MeetingRouter.post(MinutesPath + "/suggestions")
async def suggest_minutes(meeting_id: PositiveInt, request: Request, service: Minutes, key: RequestKey):
    return private_result(await service.suggest(meeting_id, await private_payload(request, SourceSelection, 4096), key))


@MeetingRouter.post(MinutesPath + "/versions")
async def save_minutes(meeting_id: PositiveInt, request: Request, service: Minutes, key: RequestKey):
    return private_result(await service.save_minutes(meeting_id, await private_payload(request, SaveMinutes, 100000), key))


@MeetingRouter.get(MinutesVersionPath)
async def minutes_version(meeting_id: PositiveInt, minute_id: PositiveInt, service: Minutes):
    return private_result(await service.get_minutes(meeting_id, minute_id))


@MeetingRouter.post(MinutesVersionPath + "/confirm")
async def confirm_minutes(meeting_id: PositiveInt, minute_id: PositiveInt, request: Request, service: Minutes):
    return private_result(await service.confirm_minutes(meeting_id, minute_id, await private_payload(request, ConfirmMinutes, 4096)))


@MeetingRouter.post(MinutesVersionPath + "/archive")
async def prepare_minutes_archive(meeting_id: PositiveInt, minute_id: PositiveInt, request: Request, service: Minutes):
    return private_result(await service.prepare_minutes_archive(meeting_id, minute_id, await private_payload(request, ArchiveMinutes, 4096)))


@MeetingRouter.post(MinutesVersionPath + "/archive-content")
async def complete_minutes_archive(meeting_id: PositiveInt, minute_id: PositiveInt, service: Minutes):
    return private_result(await service.complete_minutes_archive(meeting_id, minute_id))


def decision_workspace(service: Service, storage: Storage):
    return MeetingDecisionService(service.db, service.tenant_id, service.user_id, storage)


Decisions = Annotated[MeetingDecisionService, Depends(decision_workspace)]
DecisionPath = "/{meeting_id}/decisions"
TaskPath = DecisionPath + "/{task_id}"


@MeetingRouter.get("/decision-notices/inbox")
async def decision_inbox(service: Decisions, offset: Offset = 0, unread: bool = False):
    return private_result(await service.inbox(offset, unread))


@MeetingRouter.post("/decision-notices/{notice_id}/read")
async def read_decision_notice(notice_id: PositiveInt, service: Decisions):
    return private_result(await service.read_notice(notice_id))


@MeetingRouter.get(DecisionPath)
async def decision_list(
    meeting_id: PositiveInt,
    service: Decisions,
    offset: Offset = 0,
    status: TaskStatus | Literal["overdue"] | None = None,
    mine: bool = False,
):
    return private_result(await service.list_tasks(meeting_id, offset, status, mine))


@MeetingRouter.post(DecisionPath)
async def assign_decision(meeting_id: PositiveInt, request: Request, service: Decisions, key: RequestKey):
    return private_result(await service.create_task(meeting_id, await private_payload(request, DecisionInput, 20000), key))


@MeetingRouter.get(DecisionPath + "/people")
async def decision_people(
    meeting_id: PositiveInt,
    service: Decisions,
    after: Offset = 0,
    keyword: Annotated[str, Query(max_length=64)] = "",
):
    return private_result(await service.decision_people(meeting_id, after, keyword.strip()))


@MeetingRouter.get(TaskPath)
async def decision_detail(meeting_id: PositiveInt, task_id: PositiveInt, service: Decisions, offset: Offset = 0):
    return private_result(await service.task_detail(meeting_id, task_id, offset))


@MeetingRouter.post(TaskPath + "/actions")
async def act_decision(meeting_id: PositiveInt, task_id: PositiveInt, request: Request, service: Decisions):
    return private_result(await service.act_task(meeting_id, task_id, await private_payload(request, DecisionAction, 20000)))


@MeetingRouter.post(TaskPath + "/reassign")
async def reassign_decision(meeting_id: PositiveInt, task_id: PositiveInt, request: Request, service: Decisions):
    return private_result(await service.reassign(meeting_id, task_id, await private_payload(request, ReassignDecision, 5000)))


def schedule_workspace(service: Service, storage: Storage):
    return ScheduleService(service.db, service.tenant_id, service.user_id, storage)


Schedules = Annotated[ScheduleService, Depends(schedule_workspace)]
SchedulePath = "/{meeting_id}/field-schedule"


@MeetingRouter.get(SchedulePath)
async def field_schedule(meeting_id: PositiveInt, service: Schedules, number: PositiveInt | None = None):
    return private_result(await service.get_schedule(meeting_id, number))


@MeetingRouter.get(SchedulePath + "/options")
async def field_options(meeting_id: PositiveInt, service: Schedules):
    return private_result(await service.schedule_options(meeting_id))


@MeetingRouter.get(SchedulePath + "/history")
async def field_history(meeting_id: PositiveInt, service: Schedules, offset: Offset = 0):
    return private_result(await service.schedule_history(meeting_id, offset))


@MeetingRouter.post(SchedulePath + "/check")
async def field_check(meeting_id: PositiveInt, request: Request, service: Schedules):
    return private_result(await service.check_schedule(meeting_id, await private_payload(request, SchedulePlan, 524288)))


@MeetingRouter.post(SchedulePath)
async def field_save(meeting_id: PositiveInt, request: Request, service: Schedules, key: RequestKey):
    return private_result(await service.save_schedule(meeting_id, await private_payload(request, SaveSchedule, 524288), key))


@MeetingRouter.get("/schedule-notices/inbox")
async def schedule_inbox(service: Schedules, offset: Offset = 0, unread: bool = False):
    return private_result(await service.schedule_inbox(offset, unread))


@MeetingRouter.post("/schedule-notices/{notice_id}/read")
async def schedule_read(notice_id: PositiveInt, service: Schedules):
    return private_result(await service.read_schedule_notice(notice_id))


def field_workspace(service: Service, storage: Storage):
    return FieldService(service.db, service.tenant_id, service.user_id, storage)


def packet_workspace(service: Service, storage: Storage):
    return PacketService(service.db, service.tenant_id, service.user_id, storage)


Field = Annotated[FieldService, Depends(field_workspace)]
Packets = Annotated[PacketService, Depends(packet_workspace)]
PacketPath = "/{meeting_id}/field-packets"
MobilePath = "/field/mobile"


@MeetingRouter.get(MobilePath + "/meetings")
async def mobile_meetings(service: Field, offset: Offset = 0):
    return private_result(await service.mobile_meetings(offset))


@MeetingRouter.get(MobilePath + "/decisions")
async def mobile_decisions(service: Field, offset: Offset = 0):
    return private_result(await service.mobile_decisions(offset))


@MeetingRouter.get("/{meeting_id}/field-assignments")
async def field_assignments(meeting_id: PositiveInt, service: Field):
    return private_result(await service.field_assignments(meeting_id))


@MeetingRouter.post("/{meeting_id}/field-assignments/{number}/{task_key}/arrive")
async def field_arrive(meeting_id: PositiveInt, number: PositiveInt, task_key: Key, service: Field):
    return private_result(await service.arrive(meeting_id, number, task_key))


@MeetingRouter.post("/schedule-notices/{notice_id}/reply")
async def dispatch_reply(notice_id: PositiveInt, service: Field, request: Request):
    return private_result(await service.reply(notice_id, await private_payload(request, DispatchReply, 4096)))


@MeetingRouter.get(SchedulePath + "/{number}/dispatch")
async def dispatch_status(meeting_id: PositiveInt, number: PositiveInt, service: Field, offset: Offset = 0):
    return private_result(await service.dispatch_status(meeting_id, number, offset))


@MeetingRouter.post(SchedulePath + "/dispatch/{notice_id}/followup")
async def dispatch_followup(meeting_id: PositiveInt, notice_id: PositiveInt, service: Field, request: Request):
    return private_result(await service.followup(meeting_id, notice_id, await private_payload(request, DispatchFollowup, 4096)))


@MeetingRouter.get(PacketPath + "/versions")
async def packet_versions(meeting_id: PositiveInt, service: Packets, after: Offset = 0):
    return private_result(await service.packet_versions(meeting_id, after))


@MeetingRouter.get(PacketPath + "/sources")
async def packet_sources(meeting_id: PositiveInt, round_id: PositiveInt, dossier_id: PositiveInt, service: Packets, after: Offset = 0):
    return private_result(await service.packet_sources(meeting_id, round_id, dossier_id, after))


@MeetingRouter.get(PacketPath)
async def meeting_packets(meeting_id: PositiveInt, service: Packets, offset: Offset = 0):
    return private_result(await service.meeting_packets(meeting_id, offset))


@MeetingRouter.post(PacketPath)
async def issue_packet(meeting_id: PositiveInt, service: Packets, request: Request, key: RequestKey):
    return private_result(await service.issue_packet(meeting_id, await private_payload(request, IssuePacket, 8192), key))


@MeetingRouter.post(PacketPath + "/{packet_id}/revoke")
async def revoke_packet(meeting_id: PositiveInt, packet_id: PositiveInt, service: Packets, request: Request):
    return private_result(await service.revoke_packet(meeting_id, packet_id, await private_payload(request, RevokePacket, 4096)))


@MeetingRouter.get(MobilePath + "/packets")
async def my_packets(service: Packets, offset: Offset = 0):
    return private_result(await service.my_packets(offset))


@MeetingRouter.post(MobilePath + "/packets/{packet_id}/cleanup")
async def clean_packet(packet_id: PositiveInt, service: Packets):
    return private_result(await service.clean_packet(packet_id))


@MeetingRouter.post(MobilePath + "/packets/{packet_id}/claim", response_class=Response)
async def claim_packet(packet_id: PositiveInt, request: Request, service: Service, storage: Storage):
    data = await private_payload(request, ClaimPacket, 1024)
    # Commit the receipt before sending the protected copy.
    async with dependencies.async_db_session() as db, db.begin():
        content = await PacketService(db, service.tenant_id, service.user_id, storage).claim_packet(packet_id, data.key)
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="hospital-packet-{packet_id}.hmp"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
