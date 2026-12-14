import type { ItemState, RoundState } from "./review-ui";

export type BusinessType = "LARGE_HOSPITAL_INSPECTION" | "TERTIARY_HOSPITAL_ACCREDITATION";
export type Page<T> = { items: T[]; has_more: boolean };
export type Person = { id: number; name: string; username?: string };
export type Standard = {
  id: number;
  title: string;
  version: string;
  source_name: string;
  released_at: string | null;
  source_sha256?: string;
  source_note?: string;
  release_note?: string;
  diagnostics?: {
    sheets?: { name: string; items: number; parts: Record<string, number> }[];
    tables?: { name: string; items: number }[];
    hidden_sheets?: number;
    unlabelled_cells?: string[];
    rating_notes?: string[];
  };
};
export type Round = {
  id: number;
  number: number;
  cutoff: string;
  status: RoundState;
  revision?: number;
  mode?: RoundMode;
  source_round_id?: number | null;
};
export type RoundMode = "blank" | "history" | "partial" | "revision";
export type Project = {
  id: number;
  title: string;
  standard: Standard;
  resource_id: number;
  trial: boolean;
  can_manage?: boolean;
  campuses?: Person[];
  rounds?: Round[];
};
export type Roles = {
  primary_id: number;
  collaborator_ids: number[];
  reviewer_id: number;
  substitute_id?: number | null;
  substitute_active?: boolean;
  due_on: string;
  submission_order: number;
};
export type MaterialState = "unconfigured" | "missing" | "ready";
export type Node = {
  id: number;
  key: string;
  title: string;
  code: string;
  actionable: boolean;
  revision: number;
  responsibilities?: Roles | null;
  material_state?: MaterialState;
  workflow_state?: ItemState;
};
export const materialLabels: Record<MaterialState, string> = {
  unconfigured: "待配置材料要求",
  missing: "材料有缺口",
  ready: "可见材料齐全",
};
