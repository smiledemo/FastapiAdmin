import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElDatePicker, ElInputNumber, ElSelect } from "element-plus";
import assert from "node:assert/strict";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import StandardWarehouse from "./standard-warehouse.vue";

vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "warehouse-test-key" }));

it("uses the frozen mapping when retrying a warehouse intake", async () => {
  const base = "/integration/standard-warehouse";
  const page = { can_write: true, can_findings: true, items: [], has_more: false };
  vi.mocked(api)
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ items: [{ dataset_id: 7, scope_code: "MAIN" }], has_more: false })
    .mockResolvedValueOnce({ status: "selected", event: { id: 8 } })
    .mockResolvedValueOnce({
      id: 33,
      bundle_id: 9,
      business_on: "2026-11-01",
      input_ref: "collection-batch.10",
      manifest: { mappings: [{ id: 11, table_key: "visits", version: "V1", source_id: 3 }] },
    })
    .mockRejectedValueOnce(new Error("lost response"))
    .mockResolvedValueOnce({
      id: 91,
      pin_id: 33,
      status: "ready",
      row_count: 1,
      source_count: 1,
      collection_batch_id: 10,
      source_quality_id: 27,
      evidence: { conversion_rejected: 0, findings_total: 0, target_quality: [] },
    })
    .mockResolvedValueOnce(page);

  const view = mount(StandardWarehouse, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  view.getComponent(ElSelect).vm.$emit("update:modelValue", "7/MAIN");
  view.getComponent(ElDatePicker).vm.$emit("update:modelValue", "2026-11-01");
  const [source, quality] = view.findAllComponents(ElInputNumber);
  assert(source && quality);
  source.vm.$emit("update:modelValue", 10);
  quality.vm.$emit("update:modelValue", 27);
  await flushPromises();
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    base + "/bindings",
    expect.objectContaining({
      method: "post",
      data: {
        dataset_id: 7,
        scope_code: "MAIN",
        business_on: "2026-11-01",
        collection_batch_id: 10,
        quality_id: 27,
        effective_id: 8,
      },
    })
  );
  const load = view.findAll("form")[1];
  assert(load);
  await load.trigger("submit");
  await flushPromises();
  expect(view.get('[role="alert"]').text()).toContain("入库未完成");
  await load.trigger("submit");
  await flushPromises();
  const request = expect.objectContaining({
    method: "post",
    data: { collection_batch_id: 10, quality_id: 27, pin_id: 33, mapping_id: 11 },
    headers: { "Idempotency-Key": "warehouse-test-key" },
  });
  expect(api).toHaveBeenNthCalledWith(5, base + "/batches", request);
  expect(api).toHaveBeenNthCalledWith(6, base + "/batches", request);
  expect(view.text()).toContain("中间库批次 #91");
  expect(view.text()).toContain("已入库");
  vi.mocked(api).mockResolvedValueOnce({
    name: "指标对账",
    comparable: true,
    rows_checked: 1,
    finding_count: 1,
    hospital: { numerator: "1", denominator: null, value: "1" },
    standard: { numerator: "0", denominator: null, value: "0" },
    difference: { numerator: "-1", denominator: null, value: "-1" },
    code_filter_checks: [
      {
        part: "numerator",
        hospital_field: "local",
        standard_field: "exit",
        unmapped_local_filter_codes: 0,
        mapped_codes_missing_on_standard_side: 1,
        extra_standard_filter_codes: 0,
        other_local_codes_matching_standard_filter: 0,
      },
    ],
    findings: [
      {
        row: 1,
        part: "numerator",
        kind: "inclusion_changed",
        hospital_status: "included",
        standard_status: "excluded",
        hospital_fields: ["local"],
        standard_fields: ["exit"],
        mapping: [{ target: "exit", operation: "code_map", sources: ["local"] }],
      },
    ],
  });
  const compare = view.findAll("form").at(-1);
  assert(compare);
  await compare.trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith(
    base + "/batches/91/metric-check",
    expect.objectContaining({ method: "post" })
  );
  expect(view.text()).toContain("省标筛选缺少 1 个映射结果");
  expect(view.text()).toContain("纳排变化");
  view.unmount();
});

it("loads synthetic examples and applies a scaled ratio without publishing", async () => {
  const { default: Check } = await import("./standard-metric-check.vue");
  const side = { numerator: {}, denominator: {} };
  const definition = { name: "早产率", hospital: side, standard: side, ratio_scale: "percent" };
  vi.mocked(api).mockResolvedValueOnce({
    items: [
      {
        definition,
        code: "OB-PB/EPB-03",
        description: "早产活产儿 / 活产儿",
        preview: { numerator: "3", denominator: "5", value: "60" },
      },
    ],
  });
  const view = mount(Check, { props: { batchId: 4 }, global: { plugins: [ElementPlus] } });
  await view.get("button").trigger("click");
  await flushPromises();
  expect(view.text()).toContain("3 / 5 = 60%");
  const apply = view.findAll("button").find((b) => b.text() === "套用");
  assert(apply);
  await apply.trigger("click");
  view.getComponent(ElSelect).vm.$emit("update:modelValue", "per_mille");
  await flushPromises();
  expect(view.find("textarea").exists()).toBe(false);
  vi.mocked(api).mockRejectedValueOnce(new Error("no batch"));
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith(
    "/integration/standard-warehouse/batches/4/metric-check",
    expect.objectContaining({
      data: expect.objectContaining({ name: "早产率", ratio_scale: "per_mille", precision: 2 }),
    })
  );
  view.unmount();
});

it("locates differences beyond the preview and explains unavailable ratios", async () => {
  const { default: Check } = await import("./standard-metric-check.vue");
  const view = mount(Check, { props: { batchId: 4 }, global: { plugins: [ElementPlus] } });
  const details = Array.from({ length: 101 }, (_, i) => ({
    row: i + 1,
    part: "denominator",
    kind: "invalid_input",
    hospital_status: "missing_filter_input",
    standard_status: "included",
    hospital_causes: [i === 100 ? "local_level" : "other"],
    standard_causes: [],
  }));
  vi.mocked(api).mockResolvedValueOnce({
    name: "批次",
    hospital: { incomplete_denominator: 101 },
    standard: { denominator: "0" },
    difference: {},
    comparable: false,
    rows_checked: 101,
    finding_count: 101,
    groups: { invalid_input: 101 },
    truncated: true,
    code_filter_checks: [],
    findings: [],
    details,
    contexts: {
      denominator: {
        hospital_fields: ["other", "local_level"],
        standard_fields: ["LEVEL"],
        mapping: [],
      },
    },
  });
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(view.text()).toContain("省标转换数据分母为零");
  expect(view.text()).not.toContain("仅展示前");
  const input = view.get('input[placeholder="搜索原因字段或原批次行号"]');
  for (const search of ["101", "LOCAL_LEVEL"]) {
    await input.setValue(search);
    await flushPromises();
    const rows = view.findAll(".diagnostic-filters + .el-table .el-table__row");
    expect(rows).toHaveLength(1);
    expect(rows[0]!.text()).toContain("101");
    expect(rows[0]!.text()).toContain("缺少筛选值 local_level");
  }
  view.unmount();
});

it("shows conversion errors found beyond the retained row sample", async () => {
  const row = {
    id: 42,
    status: "rejected",
    source_count: 201,
    row_count: 0,
    evidence: { conversion_rejected: 201, findings_total: 201, target_quality: [] },
  };
  vi.mocked(api)
    .mockResolvedValueOnce({ can_write: false, can_findings: true, items: [row], has_more: false })
    .mockResolvedValueOnce(row)
    .mockResolvedValueOnce({
      items: [{ row: 1, field: "level", code: "unmapped_code" }],
      has_more: false,
      total: 201,
      truncated: true,
      conversion_groups: [
        { field: "level", code: "unmapped_code", count: 200 },
        { field: "amount", code: "precision", count: 1 },
      ],
    });
  const view = mount(StandardWarehouse, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  await view
    .findAll("button")
    .find((button) => button.text() === "批次详情")!
    .trigger("click");
  await flushPromises();
  await view
    .findAll("button")
    .find((button) => button.text() === "查看异常位置")!
    .trigger("click");
  await flushPromises();
  expect(view.text()).toContain("明细保留前 200 项");
  expect(view.get("details[open]").text()).toContain("amount");
  expect(view.get("details[open]").text()).toContain("全部转换异常按字段和原因汇总");
  view.unmount();
});

it("passes selected compatible batches along with the anchored batch", async () => {
  const { default: Check } = await import("./standard-metric-check.vue");
  vi.mocked(api).mockResolvedValueOnce({
    name: "记录数",
    comparable: true,
    rows_checked: 4,
    finding_count: 0,
    hospital: { numerator: "4", denominator: null, value: "4" },
    standard: { numerator: "4", denominator: null, value: "4" },
    difference: { numerator: "0", denominator: null, value: "0" },
    findings: [],
    code_filter_checks: [],
    batches: [
      { id: 3, business_on: "2026-12-01", rows_checked: 1 },
      { id: 5, business_on: "2026-12-02", rows_checked: 3 },
    ],
  });
  const view = mount(Check, {
    props: { batchId: 3, candidates: [{ id: 5, business_on: "2026-12-02" }] },
    global: { plugins: [ElementPlus] },
  });
  view.getComponent(ElSelect).vm.$emit("update:modelValue", ["5"]);
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith(
    "/integration/standard-warehouse/batches/3/metric-check",
    expect.objectContaining({ data: expect.objectContaining({ additional_batch_ids: [5] }) })
  );
  expect(view.text()).toContain("批次 #5 · 2026-12-02 · 3 行");
  view.unmount();
});
