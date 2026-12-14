import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElSelect } from "element-plus";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import StandardAttributions from "./standard-attributions.vue";

vi.mock("../assessment/review-ui", () => ({ actionReason: vi.fn() }));
vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "attribution-key" }));

it("shows verified observations and files a separate pending attribution", async () => {
  const path = "/integration/standard-submissions/8/matches/13";
  const finding = {
    finding_no: 4,
    kind: "key_conflict",
    active_attribution_id: null,
    hospital_rows: [3, 4],
    province_rows: [],
    fields: [],
    explanations: [],
    rule: {
      verified_observations: ["duplicate_primary_key"],
      candidate_categories: ["source_data", "transformation"],
      next_step: "check_original_and_mapped_keys",
    },
  };
  const hints = { items: [finding], has_more: false, run_sha256: "frozen-hash" };
  const pending = {
    id: 6,
    finding_nos: [4],
    category: "source_data",
    evidence_ref: "SOURCE-02",
    reason: "源记录需要归口确认",
    status: "pending",
    revision: 0,
    can_decide: false,
    assessment: { affected_metric_versions: [] },
  };
  vi.mocked(api)
    .mockResolvedValueOnce(hints)
    .mockResolvedValueOnce({ items: [], has_more: false })
    .mockResolvedValueOnce(pending)
    .mockResolvedValueOnce({ ...hints, items: [{ ...finding, active_attribution_id: 6 }] })
    .mockResolvedValueOnce({ items: [pending], has_more: false });

  const view = mount(StandardAttributions, {
    props: { submissionId: 8, runId: 13 },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  expect(view.text()).toContain("已核验现象 主键重复");
  expect(view.text()).toContain("待核原因 源数据错误、转换错误");
  await view.get('input[type="checkbox"]').setValue(true);
  view.getComponent(ElSelect).vm.$emit("update:modelValue", "source_data");
  await view.get('input[maxlength="120"]').setValue("SOURCE-02");
  await view.get('input[maxlength="250"]').setValue("源记录需要归口确认");
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(path + "/attributions", {
    method: "post",
    headers: { "Idempotency-Key": "attribution-key" },
    data: {
      run_sha256: "frozen-hash",
      finding_nos: [4],
      category: "source_data",
      evidence_ref: "SOURCE-02",
      reason: "源记录需要归口确认",
      applies_from: null,
      applies_until: null,
    },
  });
  expect(view.text()).toContain("待独立审核");
  expect(view.get('input[type="checkbox"]').attributes("disabled")).toBeDefined();
  view.unmount();
});
