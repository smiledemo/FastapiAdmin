import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElInputNumber, ElSelect } from "element-plus";
import assert from "node:assert/strict";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import StandardRemediation from "./standard-remediation.vue";

vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: () => "remediation-key" }));

it("submits a new reconciliation run and presents the pending review state", async () => {
  const base = "/integration/standard-remediation";
  const task = {
    id: 12,
    title: "核对报送时间",
    measure: "重采并复核",
    due_on: "2026-12-15",
    severity: "urgent",
    status: "in_progress",
    assignee_id: 11,
    reviewer_id: 14,
    attempt: 2,
    revision: 5,
    actions: ["submit"],
  };
  const detail = { ...task, sources: [], history: [], history_truncated: false };
  const page = { items: [task], has_more: false, can_dispatch: false };
  vi.mocked(api)
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce(detail)
    .mockResolvedValueOnce({ id: 12 })
    .mockResolvedValueOnce({
      ...detail,
      status: "pending_review",
      revision: 6,
      actions: ["withdraw"],
    })
    .mockResolvedValueOnce({ ...page, items: [{ ...task, status: "pending_review" }] });
  const view = mount(StandardRemediation, { global: { plugins: [ElementPlus] } });
  await flushPromises();
  const open = view.findAll("button").find((item) => item.text() === "办理记录");
  assert(open);
  await open.trigger("click");
  await flushPromises();
  const [, action] = view.findAllComponents(ElSelect);
  assert(action);
  action.vm.$emit("update:modelValue", "submit");
  await flushPromises();
  view.getComponent(ElInputNumber).vm.$emit("update:modelValue", 29);
  await view.get('input[maxlength="120"]').setValue("RERUN-29");
  await view.get('input[maxlength="250"]').setValue("已完成重新核对");
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    base + "/12/actions",
    expect.objectContaining({
      method: "post",
      headers: { "Idempotency-Key": "remediation-key" },
      data: expect.objectContaining({
        action: "submit",
        revision: 5,
        proof: { kind: "rematch", run_id: 29, evidence_ref: "RERUN-29" },
      }),
    })
  );
  expect(view.text()).toContain("待复核");
  view.unmount();
});
