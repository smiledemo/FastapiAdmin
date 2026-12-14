import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElDatePicker, ElInputNumber, ElSelect } from "element-plus";
import assert from "node:assert/strict";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import StandardEffective from "./standard-effective.vue";

vi.mock("../archive/intake", () => ({
  api: vi.fn(),
  newKey: () => "effective-test-key",
}));

it("resolves a historical business date and schedules publication in hospital time", async () => {
  const apiRoot = "/integration/standard-release-bundles";
  const endpoint = apiRoot + "/effective/7/MAIN";
  const bundle = {
    id: 5,
    dataset_id: 7,
    scope_code: "MAIN",
    code: "VISIT",
    version: "V2",
    sha256: "manifest-digest",
  };
  const history = { revision: 3, can_manage: true, items: [], has_more: false };
  vi.mocked(api)
    .mockResolvedValueOnce({ items: [bundle], has_more: false })
    .mockResolvedValueOnce(history)
    .mockResolvedValueOnce({
      status: "selected",
      bundle,
      business_on: "2026-11-01",
      execution_at: "2026-12-10T01:30:00Z",
    })
    .mockResolvedValueOnce({ revision: 4 })
    .mockResolvedValueOnce({ ...history, revision: 4 });

  const page = mount(StandardEffective, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  const selector = page.getComponent(ElSelect);
  selector.vm.$emit("update:modelValue", 5);
  selector.vm.$emit("change", 5);
  await flushPromises();
  expect(api).toHaveBeenCalledWith(endpoint + "/history", { params: { offset: 0 } });

  const [on, at, from, until, execution] = page.findAllComponents(ElDatePicker);
  const [query, register] = page.findAll("form");
  assert(on && at && from && until && execution && query && register);
  on.vm.$emit("update:modelValue", "2026-11-01");
  at.vm.$emit("update:modelValue", "2026-12-10T09:30:00");
  await flushPromises();
  await query.trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(endpoint + "/resolve", {
    params: { on: "2026-11-01", at: "2026-12-10T09:30:00+08:00" },
  });
  expect(page.text()).toContain("已选定版本");

  page.getComponent(ElInputNumber).vm.$emit("update:modelValue", 18);
  from.vm.$emit("update:modelValue", "2026-11-01");
  until.vm.$emit("update:modelValue", "2026-12-31");
  execution.vm.$emit("update:modelValue", "2026-12-12T11:00:00");
  await page.get('input[maxlength="120"]').setValue("IMPACT-18");
  await page.get('input[maxlength="250"]').setValue("已核对试算证据");
  await register.trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(endpoint + "/actions", {
    method: "post",
    headers: { "Idempotency-Key": "effective-test-key" },
    data: {
      action: "publish",
      revision: 3,
      bundle_id: 5,
      bundle_sha256: "manifest-digest",
      trial_id: 18,
      data_from: "2026-11-01",
      data_until: "2026-12-31",
      execution_at: "2026-12-12T11:00:00+08:00",
      evidence_ref: "IMPACT-18",
      reason: "已核对试算证据",
    },
  });
  expect(page.text()).toContain("已保存修订 4");
  page.unmount();
});
