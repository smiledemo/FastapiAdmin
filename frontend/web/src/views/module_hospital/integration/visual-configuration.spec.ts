import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElInput, ElSelect, ElPopconfirm } from "element-plus";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import VersionEditor from "./standard-version-editor.vue";
import RecordGrid from "./record-grid.vue";
import {
  conditionGroups,
  entriesPayload,
  fromSource,
  rulePayload,
  tablesPayload,
} from "./standard-form";
import { definitionData } from "./metric-definition";
import CodeEntries from "./code-entries.vue";
import { utils, write } from "xlsx";

vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "test-key" }));
const global = { plugins: [ElementPlus] };
const page = (...items: unknown[]) => ({ items, has_more: false });
beforeEach(() => vi.resetAllMocks());

it("preserves codes and forces review before registering conditional fields", () => {
  const table = fromSource({
    table: "EMR_SAMPLE",
    keys: [{ 主键: "ID" }],
    fields: [
      {
        标识符: "ID",
        名称: "编码",
        数据类型: "VARCHAR2",
        数据长度: "20",
        填报要求: "是",
        值域代码: "分类表",
      },
      { 标识符: "DAY", 名称: "时间", 数据类型: "DATE", 填报要求: "条件必填" },
    ],
  });
  table.grain = "每次就诊";
  expect(() => tablesPayload([table])).toThrow("值域");
  Object.assign(table.fields[0]!, { domainRole: "code", code_set_version_id: 9 });
  expect(() => tablesPayload([table])).toThrow("类型");
  table.fields[1]!.data_type = "date";
  expect(() => tablesPayload([table])).toThrow("控制字段");
  table.fields[1]!.required_when = { field: "ID", values: ["01"] };
  const [t] = tablesPayload([table]);
  expect(conditionGroups(t?.fields[1]?.required_when)[0]?.[0]?.values).toEqual(["01"]);
  expect(t?.fields[0]).not.toHaveProperty("domainRole");
  const code = { code: "01", title: "首项", status: "active" };
  expect(entriesPayload([code])[0]?.code).toBe("01");
  expect(() => entriesPayload([code, code])).toThrow("重复");
});

it("builds typed value sets and ratio terms without stringifying codes", () => {
  const r = {
    table_key: "T",
    field: "code",
    kind: "in_set",
    id: "Q",
    max_unexpected: 0,
    values: ["01", 1, false],
  };
  expect(rulePayload(r)).toEqual(r);
  const side = {
    numerator: {
      filters: [{ field: "code", values: ["01"] }],
      ranges: [{ field: "weeks", minimum: 28, below: 37 }],
    },
    denominator: {},
  };
  const request = definitionData({
    name: "测试",
    hospital: side,
    standard: side,
    ratio_scale: "per_ten_thousand",
    precision: 3,
  });
  expect(request.standard.numerator.filters?.[0]?.values).toEqual(["01"]);
  expect(request.standard.numerator.ranges?.[0]?.below).toBe(37);
  expect(request.precision).toBe(3);
  expect(() =>
    definitionData({
      name: "无效",
      hospital: side,
      standard: { numerator: { aggregation: "sum", field: "amount" }, denominator: {} },
    })
  ).toThrow("汇总方式");
});

it("edits and deletes tabular values while keeping a leading zero", async () => {
  const values: Record<string, string | number | boolean | null>[] = [];
  const v = mount(RecordGrid, {
    global,
    props: { fields: ["local"], limit: 2, modelValue: values },
  });
  await v.get("button").trigger("click");
  await v.setProps({ modelValue: [...values] });
  v.getComponent(ElSelect).vm.$emit("change", "string");
  await flushPromises();
  await v.setProps({ modelValue: [...values] });
  v.getComponent(ElInput).vm.$emit("input", "01");
  expect(values[0]?.local).toBe("01");
  await v.get("td button").trigger("click");
  expect(v.props("modelValue")).toHaveLength(0);
  v.unmount();
});

it("reads the displayed Excel code and preserves it in a candidate version", async () => {
  const book = utils.book_new(),
    sheet = utils.aoa_to_sheet([
      ["编码", "名称"],
      [1, "普通"],
    ]);
  sheet.A2.z = "00";
  utils.book_append_sheet(book, sheet, "字典");
  const bytes = write(book, { type: "array", bookType: "xlsx" });
  const v = mount(CodeEntries, { props: { modelValue: [] }, global });
  const input = v.get('input[type="file"]');
  Object.defineProperty(input.element, "files", {
    value: [{ arrayBuffer: async () => bytes, size: bytes.byteLength }],
  });
  await input.trigger("change");
  await vi.waitFor(() => expect(v.text()).toContain("追加到表格"));
  await v
    .findAll("button")
    .find((b) => b.text() === "追加到表格")!
    .trigger("click");
  expect(v.emitted("update:modelValue")?.[0]?.[0]).toEqual([
    { code: "01", title: "普通", status: "active" },
  ]);
  v.unmount();
});

it("submits a reviewed dictionary with its source revision directly from controls", async () => {
  vi.mocked(api)
    .mockResolvedValueOnce(page({ id: 8, title: "省标", revision: 4 }))
    .mockResolvedValueOnce(page())
    .mockResolvedValueOnce({
      candidates: [
        { file: "等级", sheet: "sheet", sha256: "test", entries: [{ code: "01", title: "首项" }] },
      ],
      pending: [],
    })
    .mockResolvedValueOnce({ id: 9 });
  const v = mount(VersionEditor, {
    global,
    props: { kind: "code-sets", path: "/integration/standard-code-sets/3/versions" },
  });
  await v.get("button").trigger("click");
  await flushPromises();
  v.getComponent(ElSelect).vm.$emit("update:modelValue", 8);
  v.getComponent(ElInput).vm.$emit("update:modelValue", "V1");
  await v
    .findAll("button")
    .find((b) => b.text().includes("选择山东省"))!
    .trigger("click");
  await flushPromises();
  v.getComponent(CodeEntries).getComponent(ElSelect).vm.$emit("update:modelValue", "等级");
  await flushPromises();
  await v
    .findAll("button")
    .find((b) => b.text() === "带入空表")!
    .trigger("click");
  await flushPromises();
  v.findAllComponents(ElPopconfirm)[0]!.vm.$emit("confirm");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith(
    "/integration/standard-code-sets/3/versions",
    expect.objectContaining({
      method: "post",
      data: expect.objectContaining({
        source_id: 8,
        source_revision: 4,
        version: "V1",
        entries: [expect.objectContaining({ code: "01" })],
      }),
    })
  );
  expect(v.emitted("saved")).toEqual([[9]]);
  v.unmount();
});

it("limits release component selectors to the pinned dataset version", async () => {
  const component = { dataset_version_id: 12, id: 7, version: "V1" };
  vi.mocked(api)
    .mockResolvedValueOnce(page({ id: 1 }))
    .mockResolvedValueOnce(page({ id: 12 }))
    .mockResolvedValueOnce(page())
    .mockResolvedValueOnce({ snapshot: { definition: { tables: [] } } })
    .mockResolvedValueOnce(page(component, { ...component, id: 8, dataset_version_id: 13 }))
    .mockResolvedValueOnce(
      page({ ...component, kind: "quality" }, { ...component, kind: "caliber" })
    );
  const v = mount(VersionEditor, {
    global,
    props: { kind: "release-bundles", path: "/integration/standard-release-bundles" },
  });
  await v.get("button").trigger("click");
  await flushPromises();
  const selects = v.findAllComponents(ElSelect);
  selects[0]!.vm.$emit("change", 1);
  await flushPromises();
  selects[1]!.vm.$emit("change", 12);
  await flushPromises();
  for (const s of v.findAllComponents(ElSelect).slice(-3)) {
    expect(s.findAllComponents({ name: "ElOption" }).map((o) => o.props("value"))).toEqual([7]);
  }
  v.unmount();
});

it("copies entries into a new draft without changing the historical response", async () => {
  const original = [{ code: "01", title: "原名称", status: "active" }];
  vi.mocked(api)
    .mockResolvedValueOnce(page({ id: 8, title: "省标", revision: 4 }))
    .mockResolvedValueOnce(page({ id: 9, version: "V1" }))
    .mockResolvedValueOnce({ entries: original });
  const v = mount(VersionEditor, {
    global,
    props: { kind: "code-sets", path: "/integration/standard-code-sets/3/versions" },
  });
  await v.get("button").trigger("click");
  await flushPromises();
  v.findAllComponents(ElSelect)[1]!.vm.$emit("update:modelValue", 9);
  await flushPromises();
  await v
    .findAll("button")
    .find((b) => b.text().startsWith("从上一版"))!
    .trigger("click");
  await flushPromises();
  await v.get('input[placeholder="名称"]').setValue("新名称");
  expect(v.getComponent(CodeEntries).props("modelValue")[0]?.title).toBe("新名称");
  expect(original[0]?.title).toBe("原名称");
  v.unmount();
});

it("keeps quality configuration independent of metric permissions", async () => {
  vi.mocked(api).mockResolvedValueOnce(page()).mockResolvedValueOnce(page());
  const v = mount(VersionEditor, {
    global,
    props: { kind: "governance-versions", path: "/integration/standard-governance-versions" },
  });
  await v.get("button").trigger("click");
  await flushPromises();
  expect(api).toHaveBeenCalledTimes(1);
  await v.get('input[value="caliber"]').setValue(true);
  await flushPromises();
  expect(vi.mocked(api).mock.calls[1]?.[0]).toBe("/metrics");
  v.unmount();
});

it("identifies invalid codes, periods and unreachable conditions before submitting", () => {
  const entry = { code: "01", title: "等级", status: "active" };
  expect(() => entriesPayload([entry, { ...entry, code: " 01 " }])).toThrow("重复");
  expect(() =>
    entriesPayload([
      entry,
      { ...entry, code: "0 2", title: "", data_from: "2026-11-01", data_until: "2026-10-31" },
    ])
  ).toThrow(/第 2 行.*编码.*名称.*截止日期/);
  const table = fromSource({
    table: "TEST",
    keys: [{ 主键: "ID" }],
    fields: [
      { 标识符: "ID", 名称: "编码", 数据类型: "INTEGER", 填报要求: "是" },
      { 标识符: "NAME", 名称: "名称", 数据类型: "VARCHAR2", 填报要求: "条件必填" },
    ],
  });
  table.grain = "每条";
  table.fields[1]!.required_when = { field: "ID", values: ["01"] };
  expect(() => tablesPayload([table])).toThrow("前导零");
  table.fields[1]!.name = "id";
  expect(() => tablesPayload([table])).toThrow("技术名");
});

it("searches only the pinned control dictionary and ignores late results", async () => {
  const { default: TriggerCodes } = await import("./trigger-codes.vue");
  let resolveOld!: (result: unknown) => void;
  vi.mocked(api)
    .mockReturnValueOnce(
      new Promise((resolve) => {
        resolveOld = resolve;
      })
    )
    .mockResolvedValueOnce({ items: [{ code: "01", title: "一级" }], has_more: true })
    .mockResolvedValueOnce({
      items: [{ code: "02", title: "二级", status: "retired" }],
      has_more: false,
    })
    .mockResolvedValueOnce({ items: [{ code: "03", title: "三级" }], has_more: false });
  const v = mount(TriggerCodes, { global, props: { modelValue: [], codeSetId: 2, versionId: 3 } });
  await v.setProps({ versionId: 4 });
  await flushPromises();
  resolveOld({ items: [{ code: "old", title: "旧版" }], has_more: false });
  await flushPromises();
  await v.get("button").trigger("click");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith("/integration/standard-code-sets/2/versions/4/entries", {
    params: { keyword: "", offset: 1 },
  });
  const choices = v.findAllComponents({ name: "ElOption" });
  expect(choices.map((o) => o.props("value"))).toEqual(["01", "02"]);
  expect(choices[1]!.props("disabled")).toBe(true);
  v.getComponent(ElSelect).props("remoteMethod")!("三级");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith("/integration/standard-code-sets/2/versions/4/entries", {
    params: { keyword: "三级", offset: 0 },
  });
  expect(v.getComponent(ElSelect).props("allowCreate")).toBe(false);
  v.unmount();
});

it("adds grouped conditions through the editor while preserving existing codes", async () => {
  const { default: ConditionEditor } = await import("./condition-editor.vue");
  const legacy = { field: "AREA", values: ["01"] };
  const controls = ["AREA", "LEVEL"].map((key) => ({
    key,
    name: key,
    title: key,
    meaning: key,
    data_type: "string",
    required: false,
  }));
  const view = mount(ConditionEditor, {
    global,
    props: { modelValue: legacy, controls, codeSetFor: () => undefined },
  });
  await view
    .findAll("button")
    .find((button) => button.text() === "添加且条件")!
    .trigger("click");
  const [update] = view.emitted("update:modelValue")![0]!;
  expect(update).toEqual({ any_of: [[legacy, { field: "", values: [], operator: "in" }]] });
  await view.setProps({ modelValue: update as { any_of: Array<Array<typeof legacy>> } });
  await view
    .findAll("button")
    .find((button) => button.text() === "添加或条件组")!
    .trigger("click");
  expect(view.emitted("update:modelValue")![1]![0]).toMatchObject({
    any_of: [[legacy, { field: "" }], [{ field: "" }]],
  });
  view.unmount();
});

it("imports two dictionary volumes and rejects overlapping intervals", async () => {
  function workbook(filename: string, code: string) {
    const book = utils.book_new();
    utils.book_append_sheet(
      book,
      utils.aoa_to_sheet([
        ["编码", "名称"],
        [code, "名称 " + code],
      ]),
      "Sheet1"
    );
    const bytes = write(book, { type: "array", bookType: "xlsx" });
    return { name: filename, size: bytes.byteLength, arrayBuffer: async () => bytes };
  }
  const v = mount(CodeEntries, { props: { modelValue: [] }, global });
  const input = v.get('input[type="file"]');
  Object.defineProperty(input.element, "files", {
    value: [workbook("一卷.xlsx", "01"), workbook("二卷.xlsx", "02")],
  });
  await input.trigger("change");
  await vi.waitFor(() => expect(v.text()).toContain("追加到表格"));
  const append = () =>
    v
      .findAll("button")
      .find((b) => b.text() === "追加到表格")!
      .trigger("click");
  await append();
  await v.setProps({ modelValue: [{ code: "01", title: "名称 01", status: "active" }] });
  await append();
  expect(v.get('[role="alert"]').text()).toContain("区间与已追加内容重叠");
  v.findAllComponents(ElSelect)[0]!.vm.$emit("change", 1);
  await flushPromises();
  await append();
  expect(v.emitted("update:modelValue")?.at(-1)?.[0]).toEqual([
    { code: "01", title: "名称 01", status: "active" },
    { code: "02", title: "名称 02", status: "active" },
  ]);
  v.unmount();
});
