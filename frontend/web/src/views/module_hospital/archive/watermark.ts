export type Exemption = {
  id: number;
  version_id: number;
  requester_id: number;
  reviewer_id: number;
  purpose: string;
  requested_hours: number;
  requested_uses: number;
  remaining: number;
  revision: number;
  status:
    | "pending"
    | "approved"
    | "rejected"
    | "withdrawn"
    | "revoked"
    | "exhausted"
    | "expired"
    | "invalidated";
  review_until: string;
  expires_at?: string | null;
  title?: string;
};

export const exemptionLabels: Record<Exemption["status"], string> = {
  pending: "待审批",
  approved: "已批准",
  rejected: "已拒绝",
  withdrawn: "已撤回",
  revoked: "已撤销",
  exhausted: "次数已用尽",
  expired: "已到期",
  invalidated: "因档案作废终止",
};

export const formatArchiveTime = (value: string) => new Date(value).toLocaleString();
