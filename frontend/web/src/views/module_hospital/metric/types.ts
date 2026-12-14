export const systems = {
  assessment: "医院评审",
  national: "国家绩效考核",
  provincial: "省级监管",
  operations: "医院运行",
};
export const periods = { day: "日", month: "月", quarter: "季", year: "年" };
export const dimensions = { campus: "院区", department: "科室" };
export const directions = { higher: "越高越好", lower: "越低越好", neutral: "仅作监测" };
export const nullRules = { exclude: "排除空值", zero: "按零处理", error: "标记错误" };
export const zeroRules = { null: "不产生数值", zero: "结果记为零", error: "标记错误" };
export const rounding = { half_up: "四舍五入", half_even: "五成双", down: "向零截断" };
export const kinds = { count: "计数", ratio: "比率" };
export const scales = {
  percent: "百分数 %（×100）",
  per_mille: "千分数 ‰（×1000）",
  per_ten_thousand: "万分数 ‱（×10000）",
  fraction: "比值（×1）",
};
export const statusLabels = {
  draft: "草稿",
  pending_review: "待复核",
  approved: "待发布",
  published: "已发布",
  discarded: "已撤销草稿",
};
export const actionLabels = {
  edit: "编辑草稿",
  submit: "提交复核",
  approve: "复核通过",
  return: "退回修改",
  withdraw: "撤回待办",
  publish: "发布并生效",
  discard: "撤销草稿",
  create: "建立草稿",
  rollback: "发起回滚",
};

export type Formula = {
  kind: keyof typeof kinds;
  unit: string;
  direction: keyof typeof directions;
  numerator: string;
  denominator: string | null;
  ratio_scale: keyof typeof scales | null;
  inclusion: string;
  exclusion: string;
  dedupe_keys: string[];
  nulls: keyof typeof nullRules;
  anomalies: string;
  business_date: string;
  timezone: string;
  periods: (keyof typeof periods)[];
  dimensions: (keyof typeof dimensions)[];
  cutoff_rule: string;
  late_rule: string;
  source_note: string;
  mapping_note: string;
  precision: number;
  rounding: keyof typeof rounding;
  zero_denominator: keyof typeof zeroRules | null;
  threshold: string | null;
  references: { system: keyof typeof systems; edition: string; code: string; note: string }[];
};

export function blankFormula(): Formula {
  return {
    kind: "count",
    unit: "",
    direction: "neutral",
    numerator: "",
    denominator: null,
    ratio_scale: null,
    inclusion: "",
    exclusion: "",
    dedupe_keys: [],
    nulls: "exclude",
    anomalies: "",
    business_date: "",
    timezone: "Asia/Shanghai",
    periods: ["month"],
    dimensions: [],
    cutoff_rule: "",
    late_rule: "",
    source_note: "",
    mapping_note: "",
    precision: 0,
    rounding: "half_up",
    zero_denominator: null,
    threshold: null,
    references: [{ system: "operations", edition: "", code: "", note: "" }],
  };
}

export type Action = Exclude<keyof typeof actionLabels, "create" | "edit" | "rollback">;
export type Version = {
  id: number;
  number: number;
  status: keyof typeof statusLabels;
  revision: number;
  active: boolean;
  important: boolean;
  rollback_from: number | null;
  published_at: string | null;
};
export type Definition = {
  id: number;
  code: string;
  name: string;
  department: string;
  responsible: string;
  classification: number;
  active: Version | null;
  working: Version | null;
};
export type Detail = Definition & {
  campus: string | null;
  versions: Version[];
  has_more: boolean;
  can_define: boolean;
  can_work_batches: boolean;
  can_run: boolean;
};
export type VersionDetail = Version & {
  formula: Formula;
  reason: string;
  actions: (Action | "edit")[];
  events?: {
    revision: number;
    action: keyof typeof actionLabels;
    actor: string;
    occurred_at: string;
    reason: string;
  }[];
  has_more?: boolean;
};
export type Named = { id: number; name: string };
export type Options = { departments: Named[]; campuses: Named[]; can_create: boolean };
export type Page<T> = { items: T[]; has_more: boolean };
