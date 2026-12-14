import type { BusinessType, Person } from "../assessment/types";

export const states = {
  draft: "草稿",
  scheduled: "已排定",
  in_progress: "进行中",
  completed: "已结束",
  cancelled: "已取消",
};
export const transitions = {
  schedule: "排定会议",
  start: "开始会议",
  finish: "结束会议",
  cancel: "取消会议",
};
export const roles = { host: "主持人", attendee: "参会人", observer: "列席人" };
export const attendanceStates = {
  pending: "未登记",
  present: "已签到",
  absent: "缺席",
  excused: "请假",
};
export const recordKinds = { observation: "现场记录", finding: "问题定位", photo: "照片说明" };

export type MeetingState = keyof typeof states;
export type Transition = keyof typeof transitions;
export type AttendanceState = keyof typeof attendanceStates;
export type Role = keyof typeof roles;
export type RecordKind = keyof typeof recordKinds;
export type Agenda = { title: string; minutes: number; presenter_id: number | null };
export type Meeting = {
  id: number;
  resource_id: number;
  title: string;
  starts_at: string;
  ends_at: string;
  location: string;
  status: MeetingState;
  revision: number;
  opened_at: string | null;
  ended_at: string | null;
};
export type Options = {
  can_create: boolean;
  max_classification: number;
  departments: Person[];
  campuses: Person[];
};
export type Member = {
  user_id: number;
  name: string;
  role: Role;
  required: boolean;
  status?: AttendanceState;
  checked_at?: string | null;
  reason?: string | null;
  revision?: number;
};
export type MeetingProject = { id: number; title: string; business_type: BusinessType };
export type Detail = Meeting & {
  participants: Member[];
  agenda: Agenda[];
  project: MeetingProject | null;
  can_manage: boolean;
  can_plan: boolean;
  can_attach: boolean;
  can_record: boolean;
  can_check_in: boolean;
  can_access_recordings?: boolean;
  actions: Transition[];
};
export type Attachment = {
  id: number;
  reason: string | null;
  source: {
    version_id: number;
    version_no: number;
    title: string;
    location: { page_label?: string } | null;
  } | null;
};
export type FieldRecord = {
  id: number;
  kind: RecordKind;
  location: string;
  content: string;
  created_by: number;
  created_at: string;
  link: {
    round_id: number;
    node_id: number;
    issue_id: number | null;
    round_number: number;
    code: string;
    title: string;
  } | null;
  attachments: Attachment[];
};
