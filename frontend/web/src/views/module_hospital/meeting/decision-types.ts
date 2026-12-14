import type { Attachment } from "./types";

export const taskStates = {
  assigned: "待办理",
  in_progress: "办理中",
  pending_review: "待复核",
  closed: "已完成",
};
export const taskActions: Record<string, string> = {
  assign: "派发",
  start: "开始办理",
  progress: "更新进展",
  submit: "提交成果",
  return: "退回补办",
  close: "复核通过",
  withdraw: "撤回提交",
  remind: "催办",
  reassign: "改派或调整期限",
};
export const noticeLabels: Record<string, string> = {
  assigned: "新任务",
  submitted: "成果待复核",
  return: "任务退回",
  withdraw: "成果撤回",
  closed: "任务完成",
  remind: "催办",
  reassigned: "分工或期限已调整",
  due: "今日到期",
  overdue: "逾期督办",
};

export type Task = {
  id: number;
  title: string;
  instruction: string;
  status: keyof typeof taskStates;
  overdue: boolean;
  assignee_id: number;
  reviewer_id: number;
  due_on: string;
  revision: number;
};
export type TaskEvent = {
  id: number;
  action: string;
  note: string;
  created_at: string;
  proof: Attachment | null;
};
export type TaskDetail = Task & {
  source: {
    minutes_number: number;
    decision: string;
    segment: {
      index: number;
      start_ms: number;
      recording_id: number;
      transcript_id: number;
    } | null;
  };
  assignee_name: string | null;
  reviewer_name: string | null;
  actions: string[];
  can_reassign: boolean;
  history: TaskEvent[];
  has_more: boolean;
};
