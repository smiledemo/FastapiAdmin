export type WorkflowState =
  | "draft"
  | "pending_review"
  | "approved"
  | "published"
  | "archived"
  | "voided";
export type WorkflowAction =
  | "submit"
  | "approve"
  | "return"
  | "withdraw"
  | "publish"
  | "archive"
  | "void";
export type Approval = {
  id: number;
  status: "pending" | "approved" | "returned" | "withdrawn" | "expired" | "invalidated";
  submitted_revision: number;
  submitted_by: number;
  reviewer_id: number;
  substitute_id?: number | null;
  active_reviewer_id?: number;
  escalated_at?: string | null;
  collaborators?: { user_id: number; position: number; completed_at: string | null }[];
  submission_note: string;
  submitted_at: string;
  due_at: string;
  decided_by?: number;
  decided_at?: string;
  decision_note?: string;
};
export const workflowLabels: Record<WorkflowState, string> = {
  draft: "草稿",
  pending_review: "待审核",
  approved: "审核通过",
  published: "已发布",
  archived: "已归档",
  voided: "已作废",
};
export const approvalLabels: Record<Approval["status"], string> = {
  pending: "待审核",
  approved: "已通过",
  returned: "已退回",
  withdrawn: "已撤回",
  expired: "已到期",
  invalidated: "因作废终止",
};
