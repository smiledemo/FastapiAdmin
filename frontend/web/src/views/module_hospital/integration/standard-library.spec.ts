import { flushPromises, mount } from "@vue/test-utils";
import { expect, it, vi, beforeEach } from "vitest";
import ElementPlus, { ElInputNumber, ElSelect, ElPopconfirm } from "element-plus";
import { api } from "../archive/intake";
import Library from "./standard-library.vue";
import Editor from "./standard-mapping-editor.vue";
import Review from "./release-review.vue";
vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "approval-key" }));
const global = { plugins: [ElementPlus] };
const page = (...items: unknown[]) => ({ items, has_more: false });
const table = {
  key: "admission",
  title: "入院",
  fields: [{ key: "visit", title: "就诊编号", name: "VISIT", meaning: "就诊编号", required: true }],
};
beforeEach(() => vi.resetAllMocks());
it("opens a frozen dataset from its own catalog and keeps reviewer fields read-only", async () => {
  vi.mocked(api)
    .mockResolvedValueOnce(page({ id: 4, code: "TEST", title: "测试系列" }))
    .mockResolvedValueOnce(page({ id: 9, version: "V1" }))
    .mockResolvedValueOnce({ id: 9, version: "V1", snapshot: { definition: { tables: [table] } } });
  const view = mount(Library, { global, props: { inventory: true, edit: false, review: false } });
  await flushPromises();
  for (const label of ["版本管理", "查看"]) {
    await view
      .findAll("button")
      .find((b) => b.text() === label)!
      .trigger("click");
    await flushPromises();
  }
  expect(api).toHaveBeenLastCalledWith("/integration/standard-datasets/4/versions/9");
  expect(view.text()).toContain("就诊编号");
  expect(view.findComponent(Editor).exists()).toBe(false);
  expect(view.text()).not.toContain("登记新版本");
  view.unmount();
});
it("binds mapping to target version and prevents missing mandatory mappings", async () => {
  const view = mount(Editor, { global, props: { dataset: 4, versionId: 9, table } });
  vi.mocked(api).mockResolvedValueOnce({ id: 88 });
  const numbers = view.findAllComponents(ElInputNumber);
  numbers[0]!.vm.$emit("update:modelValue", 7);
  numbers[1]!.vm.$emit("update:modelValue", 3);
  const inputs = view
    .findAll(".fields")
    .at(0)!
    .findAll(".el-input:not(.el-input-number .el-input) input");
  await inputs[0]!.setValue("map1");
  await inputs[1]!.setValue("样本核对");
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(view.text()).toContain("必配字段存在遗漏");
  view.getComponent(ElSelect).vm.$emit("update:modelValue", "copy");
  await flushPromises();
  await view.get('input[placeholder="源字段"]').setValue("local_visit");
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    "/integration/standard-mappings",
    expect.objectContaining({
      data: expect.objectContaining({
        source_id: 7,
        source_revision: 3,
        dataset_id: 4,
        dataset_version_id: 9,
        table_key: "admission",
        rules: [{ target: "visit", operation: "copy", sources: ["local_visit"] }],
      }),
    })
  );
  view.unmount();
});
it("compares against the pinned baseline and approves the displayed revision", async () => {
  const view = mount(Review, {
    global,
    props: {
      edit: false,
      review: true,
      bundle: { id: 5, status: "pending_review", revision: 2, sha256: "hash", previous_id: 3 },
    },
  });
  vi.mocked(api)
    .mockResolvedValueOnce({ comparable: true, changes: { items: [], total: 0 }, impact: {} })
    .mockResolvedValueOnce({});
  await view
    .findAll("button")
    .find((b) => b.text() === "变更影响分析")!
    .trigger("click");
  await flushPromises();
  expect(api).toHaveBeenCalledWith("/integration/standard-release-bundles/5/compare", {
    params: { offset: 0, baseline_id: 3 },
  });
  await view.get('input[placeholder="办理理由"]').setValue("核验完成");
  view.findAllComponents(ElPopconfirm)[0]!.vm.$emit("confirm");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith("/integration/standard-release-bundles/5/review-actions", {
    method: "post",
    headers: { "Idempotency-Key": "approval-key" },
    data: {
      action: "approve",
      revision: 2,
      bundle_sha256: "hash",
      reason: "核验完成",
      evidence_ref: null,
    },
  });
  expect(view.emitted("changed")).toHaveLength(1);
  view.unmount();
});

it("searches the source dictionary before registering a dataset", async () => {
  const { default: Source } = await import("./shandong-source.vue");
  vi.mocked(api).mockResolvedValueOnce({
    document: { file: "测试目录" },
    counts: { fields: 2 },
    tables: [
      { table: "TEST_A", keys: [], fields: [{ 名称: "测试" }] },
      {
        table: "EMR_GENERAL_NURSING",
        keys: [{ 主键: "ID" }],
        fields: [{ 名称: "护理等级", 标识符: "NURSE_LEVEL_CODE" }],
      },
    ],
    value_sets: [{ file: "护理等级.xls", sha256: "digest" }],
  });
  const view = mount(Source, { global });
  const details = view.get("details");
  details.element.open = true;
  await details.trigger("toggle");
  await flushPromises();
  await view.get('input[placeholder^="跨表"]').setValue("护理等级");
  await flushPromises();
  expect(view.text()).toContain("NURSE_LEVEL_CODE");
  expect(view.text()).toContain("护理等级.xls");
  expect(api).toHaveBeenCalledTimes(1);
  view.unmount();
});
