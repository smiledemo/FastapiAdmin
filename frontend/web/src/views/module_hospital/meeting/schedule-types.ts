export type Window = { start: string; end: string };
export type Site = { key: string; name: string; campus_id: number | undefined; windows: Window[] };
export type Staff = { user_id: number | undefined; mode: "onsite" | "remote" };
export type Task = {
  key: string;
  title: string;
  team: string;
  priority: "high" | "normal" | "low";
  minutes: number;
  predecessors: string[];
  staff: Staff[];
  site: string | null;
  start: string | null;
  decision_id: number | null;
};
export type Plan = {
  sites: Site[];
  availability: { user_id: number | undefined; windows: Window[] }[];
  travel: { from_campus: number | undefined; to_campus: number | undefined; minutes: number }[];
  default_travel_minutes: number;
  tasks: Task[];
};
export type Conflict = {
  code: string;
  task?: string;
  other_task?: string | null;
  tasks?: string[];
  person_id?: number;
  site?: string;
  campus_id?: number;
  external?: boolean;
  required_minutes?: number;
};
export type ScheduleVersion = {
  number: number;
  active: boolean;
  reason?: string;
  created_at: string;
};
export const priorities = { high: "高", normal: "普通", low: "低" };
export const issueLabels: Record<string, string> = {
  cycle: "任务依赖成环",
  unknown_predecessor: "前置任务不存在",
  dependency_time: "前置任务须先排定并在本任务开始前结束",
  unknown_venue: "场地已不存在",
  duplicate_venue: "同院区的场地名称重复",
  missing_person: "请指定任务人员",
  missing_venue: "到场任务须安排场地",
  venue_window: "超出场地可用时间窗",
  person_window: "超出人员可用时间窗",
  person_overlap: "人员时段重叠",
  venue_overlap: "场地时段重叠",
  travel: "跨院区移动时间不足",
  unknown_campus: "院区不可用",
  unavailable_person: "人员当前无权参与该会议",
  unknown_decision: "会议决议任务不可用",
};
