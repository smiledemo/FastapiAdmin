import { FormIssue } from "./ledger";
export type Scalar = string | number | boolean | null;
export type Term = {
  aggregation?: "sum" | "count";
  field?: string;
  filters?: { field: string; values: Scalar[] }[];
  ranges?: { field: string; minimum?: number; below?: number | null; integer?: boolean }[];
};
type Side = { numerator: Term; denominator?: Term };
export type Definition = {
  name: string;
  table?: string;
  hospital: Side;
  standard: Side;
  ratio_scale?: string;
  precision?: number;
};
export const sides = { hospital: "医院原始数据", standard: "省标转换数据" };
export function termData(t: Term): Term {
  const out: Term = { aggregation: t.aggregation ?? "count" };
  if (out.aggregation === "sum") {
    if (!t.field?.trim()) throw new FormIssue("请填写求和字段。");
    out.field = t.field.trim();
  }
  if (t.filters?.length) {
    if (
      t.filters.some((f) => !f.field.trim() || !f.values.length || f.values.some((v) => v == null))
    )
      throw new FormIssue("请填写筛选字段和允许值。");
    out.filters = t.filters;
  }
  if (t.ranges?.length) {
    if (
      t.ranges.some(
        (r) =>
          !r.field.trim() ||
          r.minimum == null ||
          !Number.isSafeInteger(r.minimum) ||
          (r.below != null && (!Number.isSafeInteger(r.below) || r.below <= r.minimum))
      )
    )
      throw new FormIssue("请填写区间字段和整数下界，上界须大于下界。");
    out.ranges = t.ranges;
  }
  return out;
}
export function definitionData(d: Definition) {
  if (!d.name.trim()) throw new FormIssue("请填写指标名称。");
  const ratio = !!d.hospital.denominator;
  const body = (side: Side) => ({
    numerator: termData(side.numerator),
    ...(ratio ? { denominator: termData(side.denominator!) } : {}),
  });
  const hospital = body(d.hospital),
    standard = body(d.standard);
  if (
    hospital.numerator.aggregation !== standard.numerator.aggregation ||
    hospital.denominator?.aggregation !== standard.denominator?.aggregation
  )
    throw new FormIssue("请保持两侧对应的汇总方式一致。");
  return {
    name: d.name,
    hospital,
    standard,
    ...(d.table ? { table: d.table } : {}),
    ...(ratio ? { ratio_scale: d.ratio_scale ?? "fraction", precision: d.precision ?? 2 } : {}),
  };
}
