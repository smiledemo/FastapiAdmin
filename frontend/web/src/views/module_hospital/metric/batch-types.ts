export const batchStatuses = {
  draft: "填报中",
  returned: "退回补正",
  submitted: "待审核",
  approved: "已审核",
};
export const batchActions = {
  submit: "汇总并提交",
  approve: "审核通过",
  return: "退回补正",
  seal: "封账",
};
export type BatchAction = Exclude<keyof typeof batchActions, "seal">;
export type Batch = {
  id: number;
  version_id: number;
  previous_id: number | null;
  period: string;
  starts_on: string;
  ends_on: string;
  cutoff: string;
  status: keyof typeof batchStatuses;
  revision: number;
  reason: string;
  reviewed_at: string | null;
  sealed_at: string | null;
  sealed_run_id: number | null;
  revision_kind: "late" | "sealed_revision" | "correction" | null;
};
export type Assignment = { campus_id?: number; department_id?: number; assignee_id?: number };
export type BatchRow = {
  id: number;
  assignee_id: number;
  revision: number;
  numerator: number | null;
  denominator: number | null;
  editable: boolean;
  organisation: { campus?: string; department?: string; assignee: string };
  provenance: { mode: "csv" | "manual"; source: string; filename?: string; at: string } | null;
};
export type BatchDetail = Batch & {
  formula: { kind: "ratio" | "count"; unit: string; zero_denominator: string | null };
  rows: BatchRow[];
  actions: BatchAction[];
  can_reassign: boolean;
  can_correct: boolean;
  can_seal: boolean;
  successor_id: number | null;
  totals: {
    numerator: number;
    denominator: number | null;
    value: string | null;
    unit: string;
  } | null;
  history: { action: BatchAction | "seal"; actor: number; at: string; reason: string }[];
};
export type ImportCheck = {
  accepted: number;
  committed: boolean;
  errors: { line: number; message: string }[];
};
