import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElFormItem, ElInputNumber, ElSelect } from "element-plus";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import Reports from "./index.vue";

vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "report-key" }));

it("submits a scoped reconciliation template and attaches the report through the archive", async () => {
  const page = { items: [], has_more: false, can_reconcile: true };
  const options = {
    can_create: true,
    max_classification: 1,
    departments: [{ id: 7, name: "医务处" }],
    campuses: [],
  };
  vi.mocked(api)
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce(options)
    .mockResolvedValueOnce([{ id: 8, name: "统计报告" }])
    .mockResolvedValueOnce([{ id: 9, name: "院省差异" }])
    .mockResolvedValueOnce({ version_id: 45 })
    .mockResolvedValueOnce({ ready: true })
    .mockResolvedValueOnce(page);
  const view = mount(Reports, { attachTo: document.body, global: { plugins: [ElementPlus] } });
  await flushPromises();
  await view
    .findAll("button")
    .find((item) => item.text() === "生成报告")
    ?.trigger("click");
  await flushPromises();

  function field(label: string) {
    const item = view.findAllComponents(ElFormItem).find((item) => item.props("label") === label);
    if (!item) throw new Error("Missing report field " + label);
    return item;
  }
  await view.get('input[maxlength="150"]').setValue("院省差异日报");
  field("报告模板").getComponent(ElSelect).vm.$emit("update:modelValue", "reconciliation");
  await flushPromises();
  field("范围参考报送批次编号").getComponent(ElInputNumber).vm.$emit("update:modelValue", 24);
  field("归属科室").getComponent(ElSelect).vm.$emit("update:modelValue", 7);
  field("档案目录").getComponent(ElSelect).vm.$emit("update:modelValue", 8);
  field("档案分类").getComponent(ElSelect).vm.$emit("update:modelValue", 9);
  await view.get("form").trigger("submit");
  await flushPromises();

  expect(api).toHaveBeenCalledWith("/reports", {
    method: "post",
    data: expect.objectContaining({
      title: "院省差异日报",
      period: "day",
      reconciliation_submission_id: 24,
      owner_dept_id: 7,
      directory_id: 8,
      category_id: 9,
    }),
    headers: { "Idempotency-Key": "report-key" },
  });
  expect(api).toHaveBeenCalledWith("/reports/45/attach", { method: "post" });
  expect(view.emitted("archive")).toEqual([[45]]);
  view.unmount();
});
