export type Page<T> = { items: T[]; has_more: boolean };

export type Dispatch = {
  id: number;
  user_id?: number;
  name?: string;
  meeting_id?: number | null;
  title?: string | null;
  number?: number | null;
  created_at: string;
  read_at: string | null;
  response: "confirmed" | "unavailable" | null;
  response_note?: string;
  responded_at: string | null;
  reminded_at: string | null;
  escalated_at: string | null;
  needs_reply?: boolean;
  unread?: boolean;
};

export type Arrival = { user_id: number; task_key: string; arrived_at: string };

export type Packet = {
  id: number;
  title?: string | null;
  round_id?: number;
  dossier_id?: number;
  recipient_id?: number;
  source_ids?: number[];
  expires_at: string;
  claim_count: number;
  last_claimed_at: string | null;
  revoked_at: string | null;
  cleaned_at: string | null;
  can_claim?: boolean;
};

export function dispatchLabel(row: Dispatch) {
  if (row.response === "confirmed") return "已确认";
  if (row.response === "unavailable") return "无法执行";
  return row.read_at ? "已读，待回执" : "已送达，待回执";
}
