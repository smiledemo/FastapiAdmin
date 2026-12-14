import { api } from "../archive/intake";
import { FormIssue } from "./ledger";
export const root = "/integration/standard-";
export type Item = {
  id: number;
  code?: string;
  title?: string;
  name?: string;
  version?: string;
  revision?: number;
  dataset_version_id?: number;
  kind?: string;
  table_key?: string;
  scope_code?: string;
  number?: number;
  published_at?: string;
};
export async function options(
  path: string,
  params: Record<string, unknown> = {},
  versions = false
) {
  const rows: Item[] = [];
  for (;;) {
    const data = await api<{ items?: Item[]; versions?: Item[]; has_more: boolean }>(path, {
      params: { ...params, offset: rows.length },
    });
    const next = (versions ? data.versions : data.items) ?? [];
    rows.push(...next);
    if (!data.has_more || !next.length) return rows;
  }
}
export const label = (item: Item) =>
  [
    "#" + item.id,
    item.code,
    item.title ?? item.name,
    item.version,
    item.table_key,
    item.scope_code,
    item.revision != null ? "修订 " + item.revision : "",
  ]
    .filter(Boolean)
    .join(" · ");
export const changeKinds = {
  official_change: "官方变更",
  clarification: "口径澄清",
  local_correction: "院内修正",
  source_revision: "源系统修订",
};
export const fieldTypes = {
  string: "字符",
  integer: "整数",
  decimal: "小数",
  date: "日期",
  datetime: "日期时间",
  boolean: "布尔",
};
export type ConditionClause = { field: string; values: string[]; operator?: "in" | "not_in" };
export type RequiredWhen = ConditionClause | { any_of: ConditionClause[][] };
export function conditionGroups(condition?: RequiredWhen): ConditionClause[][] {
  if (!condition) return [];
  return "any_of" in condition ? condition.any_of : [[condition]];
}
export function conditionText(condition?: RequiredWhen) {
  return conditionGroups(condition)
    .map((group) =>
      group
        .map(
          (clause) =>
            clause.field +
            (clause.operator === "not_in" ? " 不属于 " : " 属于 ") +
            clause.values.join("、")
        )
        .join(" 且 ")
    )
    .map((group) => "(" + group + ")")
    .join(" 或 ");
}
export type Field = {
  key: string;
  name: string;
  title: string;
  meaning: string;
  data_type: string;
  required: boolean;
  unit?: string;
  length?: number;
  precision?: number;
  scale?: number;
  code_set_version_id?: number;
  required_when?: RequiredWhen;
  original?: string;
  domain?: string;
  domainRole?: string;
  checkCondition?: boolean;
};
export type Table = {
  key: string;
  name: string;
  title: string;
  grain: string;
  primary_key: string[];
  fields: Field[];
};
export type Entry = {
  code: string;
  title: string;
  meaning?: string;
  status: string;
  data_from?: string;
  data_until?: string;
};
export type Binding = { input: string; field: string; table_key: string };
export type Target = {
  table_key: string;
  field: string;
  kind: string;
  id: string;
  max_unexpected: number;
  values: (string | number | boolean | null)[];
  minimum?: number;
  maximum?: number;
};
export type SourceTable = {
  table: string;
  keys: Record<string, string>[];
  fields: Record<string, string>[];
};
export function field(): Field {
  return { key: "", name: "", title: "", meaning: "", data_type: "string", required: false };
}
export function fromSource(t: SourceTable): Table {
  const types: Record<string, string> = {
    VARCHAR2: "string",
    CHAR: "string",
    VARCHAR: "string",
    CLOB: "string",
    INTEGER: "integer",
    NUMBER: "decimal",
    "TIMESTAMP(6)": "datetime",
  };
  const keys = [...new Set(t.keys.map((k) => k.主键))];
  return {
    key: t.table,
    name: t.table,
    title: t.table,
    grain: "",
    primary_key:
      keys.length === 1
        ? (keys[0]
            ?.split(/[,，]/)
            .map((s) => s.trim())
            .filter(Boolean) ?? [])
        : [],
    fields: t.fields.map((f) => {
      const type = types[f.数据类型 ?? ""] ?? "";
      const size = f.数据长度 ?? "";
      const result: Field = {
        key: f.标识符!,
        name: f.标识符!,
        title: f.名称!,
        meaning: f.名称!,
        data_type: type,
        required: f.填报要求 === "是",
        domain: f.值域代码,
        checkCondition: f.填报要求 === "条件必填",
        original: [f.数据类型, size, f.填报要求, f.说明].filter(Boolean).join(" · "),
      };
      if (type === "string" && /^\d+$/.test(size)) result.length = Number(size);
      if (type === "decimal" && /^\d+(,\d+)?$/.test(size)) {
        const [p, s] = size.split(",");
        result.precision = Number(p);
        result.scale = Number(s ?? 0);
      }
      if (result.checkCondition) result.required_when = { field: "", values: [] };
      return result;
    }),
  };
}
function unique(values: string[], name: string) {
  if (!values.length || values.some((v) => !v?.trim()) || new Set(values).size !== values.length)
    throw new FormIssue(name + "不可为空或重复。");
}
function period(p: { data_from?: string; data_until?: string }) {
  if (p.data_from && p.data_until && p.data_until < p.data_from)
    throw new FormIssue("截止日期不能早于开始日期。");
  return { data_from: p.data_from || null, data_until: p.data_until || null };
}
export function tablesPayload(tables: Table[]) {
  unique(
    tables.map((t) => t.key),
    "表标识"
  );
  if (tables.length > 100) throw new FormIssue("单版本最多 100 张表。");
  const validName = /^[A-Za-z_][A-Za-z0-9_]{0,79}$/;
  unique(
    tables.map((t) => t.name.toLowerCase()),
    "表技术名"
  );
  return tables.map((t) => {
    if (!validName.test(t.name))
      throw new FormIssue(t.key + "：表技术名须为字母或下划线开头的英文标识，最多 80 字符。");
    if (t.fields.length > 300 || t.primary_key.length > 20)
      throw new FormIssue(t.key + "：字段最多 300 个，主键列最多 20 个。");
    unique(
      t.fields.map((f) => f.name.toLowerCase()),
      t.key + " 字段技术名"
    );
    if (!t.name || !t.grain || !t.title)
      throw new FormIssue(t.key + "：请填写表名、名称和统计粒度。");
    unique(
      t.fields.map((f) => f.key),
      t.key + " 字段标识"
    );
    if (t.primary_key.some((k) => !t.fields.some((f) => f.key === k && f.required)))
      throw new FormIssue(t.key + "：主键须引用必填字段。");
    return {
      ...t,
      fields: t.fields.map((f) => {
        const { domain, domainRole, checkCondition, ...data } = f;
        delete data.original;
        const fail = (why: string) => {
          throw new FormIssue(t.key + " / " + f.key + "：" + why);
        };
        if (!f.name || !f.title || !f.meaning || !f.data_type)
          fail("请确认技术名、名称、含义和类型。");
        if (!validName.test(f.name)) fail("技术名须为字母或下划线开头的英文标识，最多 80 字符。");
        if (domain && !domainRole) fail("请核实值域用途。");
        if (domainRole === "code" && !f.code_set_version_id) fail("请绑定代码集版本。");
        if (domainRole === "label") delete data.code_set_version_id;
        if (!["integer", "string"].includes(f.data_type) && data.code_set_version_id)
          fail("代码集仅支持整数或字符字段。");
        if (f.data_type !== "string") delete data.length;
        if (f.data_type !== "decimal") {
          delete data.precision;
          delete data.scale;
        } else if (
          (f.precision == null) !== (f.scale == null) ||
          (f.scale ?? 0) > (f.precision ?? 0)
        )
          fail("精度和小数位需成对填写且小数位不超过精度。");
        if (!data.unit) delete data.unit;
        if (checkCondition && !data.required_when) fail("请配置省标条件必填规则。");
        if (data.required_when) {
          const isGrouped = "any_of" in data.required_when;
          const groups = conditionGroups(data.required_when);
          if (f.required || !groups.length || groups.length > 10) fail("请配置 1 至 10 个条件组。");
          const clean = groups.map((group) => {
            if (
              !group.length ||
              group.length > 10 ||
              new Set(group.map((clause) => clause.field)).size !== group.length
            )
              fail("每组须有 1 至 10 项条件，控制字段不得重复。");
            return group.map((clause) => {
              const control = t.fields.find((x) => x.key === clause.field);
              if (!control || control === f || !["integer", "string"].includes(control.data_type))
                fail("请选择其他整数或字符控制字段。");
              const codes = clause.values.map((v) => v.trim());
              unique(codes, f.key + " 触发编码");
              if (codes.length > 100) fail("触发编码最多 100 个。");
              if (
                control?.data_type === "integer" &&
                codes.some((v) => !/^(0|-?[1-9][0-9]*)$/.test(v))
              )
                fail("整数控制字段不能使用带前导零或非整数的触发编码。");
              if (control?.length && codes.some((v) => Array.from(v).length > control.length!))
                fail("触发编码超过控制字段长度。");
              return { ...clause, values: codes };
            });
          });
          data.required_when = isGrouped ? { any_of: clean } : clean[0]![0]!;
        }
        return data;
      }),
    };
  });
}
export function entryProblems(rows: Entry[]) {
  const seen = new Map<string, number>();
  const problems = new Map<number, string[]>();
  function mark(i: number, text: string) {
    if (!problems.has(i)) problems.set(i, []);
    problems.get(i)!.push(text);
  }
  rows.forEach((e, i) => {
    const code = e.code.trim();
    if (!code || Array.from(code).length > 80 || /[\s\p{Cc}]/u.test(code))
      mark(i, "编码须为 1 至 80 个非空白字符");
    if (!e.title.trim() || Array.from(e.title.trim()).length > 120)
      mark(i, "名称须为 1 至 120 个字符");
    if (Array.from(e.meaning?.trim() ?? "").length > 250) mark(i, "含义超过 250 个字符");
    if (e.data_from && e.data_until && e.data_until < e.data_from) mark(i, "截止日期早于开始日期");
    if (!code) return;
    const first = seen.get(code);
    if (first == null) seen.set(code, i);
    else {
      mark(i, "编码与第 " + (first + 1) + " 行重复");
      if (!problems.get(first)?.includes("编码重复")) mark(first, "编码重复");
    }
  });
  return problems;
}
export function entriesPayload(rows: Entry[]) {
  if (!rows.length || rows.length > 50000)
    throw new FormIssue("单版本须有 1 至 50000 项，请勿将片段当作完整版本发布。");
  const problems = entryProblems(rows);
  const first = rows.findIndex((_, i) => problems.has(i));
  if (first !== -1)
    throw new FormIssue("第 " + (first + 1) + " 行：" + problems.get(first)!.join("、"));
  return rows.map((e) => ({
    ...e,
    code: e.code.trim(),
    title: e.title.trim(),
    ...period(e),
    meaning: e.meaning?.trim() || null,
  }));
}
export function rulePayload(r: Target) {
  const { values, minimum, maximum, ...base } = r;
  if (!r.id || !r.field || !r.table_key || r.max_unexpected == null)
    throw new FormIssue("请完成规则编号、目标字段及阈值。");
  if (r.kind === "between") {
    if (
      (minimum == null && maximum == null) ||
      (minimum != null && maximum != null && minimum > maximum)
    )
      throw new FormIssue("请核对区间上下界。");
    return { ...base, minimum, maximum };
  }
  if (r.kind === "in_set") {
    if (!values.length || values.some((v) => v == null || v === ""))
      throw new FormIssue("请填写允许值。");
    return { ...base, values };
  }
  return base;
}
export { period };
