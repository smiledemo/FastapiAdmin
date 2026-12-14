import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElInputNumber, ElSelect } from "element-plus";
import assert from "node:assert/strict";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import StandardTrials from "./standard-trials.vue";

vi.mock("../archive/intake", () => ({
  api: vi.fn(),
  newKey: () => "trial-retry-key",
}));

it("submits a fixed-rule metric trial and checks the stored run", async () => {
  const path = "/integration/standard-release-bundles";
  const result = {
    id: 8,
    sha256: "trial-digest",
    evidence: {
      kind: "metric",
      basis: "data_change",
      comparable: true,
      before: {
        bundle_id: 5,
        bundle_sha256: "manifest-digest",
        input: { batch_id: 10, run_id: 11 },
      },
      after: {
        bundle_id: 5,
        bundle_sha256: "manifest-digest",
        input: { batch_id: 12, run_id: 13 },
      },
      issues: [],
      delta: { value: "4", numerator: 4, denominator: null },
    },
  };
  vi.mocked(api)
    .mockResolvedValueOnce({
      items: [{ id: 5, dataset_id: 1, scope_code: "TEST", code: "VISIT", version: "V1" }],
      has_more: false,
    })
    .mockRejectedValueOnce(new Error("timeout"))
    .mockResolvedValueOnce(result)
    .mockResolvedValueOnce({ status: "matched" });

  const page = mount(StandardTrials, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  const [bundle, baseline, kind] = page.findAllComponents(ElSelect);
  assert(bundle && baseline && kind);
  bundle.vm.$emit("update:modelValue", 5);
  bundle.vm.$emit("change", 5);
  baseline.vm.$emit("update:modelValue", 5);
  kind.vm.$emit("update:modelValue", "metric");
  await flushPromises();
  const [metric, before, after] = page.findAllComponents(ElInputNumber);
  assert(metric && before && after);
  metric.vm.$emit("update:modelValue", 9);
  before.vm.$emit("update:modelValue", 11);
  after.vm.$emit("update:modelValue", 13);
  await page.get('input[maxlength="250"]').setValue("核对固定口径");
  await flushPromises();

  await page.get("form").trigger("submit");
  await flushPromises();
  expect(page.get('[role="alert"]').text()).toContain("操作未完成");
  await page.get("form").trigger("submit");
  await flushPromises();
  const request = {
    method: "post",
    data: {
      kind: "metric",
      baseline_id: 5,
      metric_id: 9,
      before_run_id: 11,
      after_run_id: 13,
      reason: "核对固定口径",
    },
    headers: { "Idempotency-Key": "trial-retry-key" },
  };
  expect(api).toHaveBeenNthCalledWith(2, path + "/5/trials", expect.objectContaining(request));
  expect(api).toHaveBeenNthCalledWith(3, path + "/5/trials", expect.objectContaining(request));
  expect(page.text()).toContain("固定版本对比快照");
  expect(page.text()).toContain("分子变化 4");
  await page
    .findAll("button")
    .find((button) => button.text() === "复现校验")
    ?.trigger("click");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith(
    path + "/5/trials/8/replay",
    expect.objectContaining({ method: "post" })
  );
  expect(page.text()).toContain("复现结果与历史摘要一致");
  page.unmount();
});
