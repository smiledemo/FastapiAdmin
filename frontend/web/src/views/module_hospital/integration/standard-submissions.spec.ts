import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElDatePicker, ElDialog, ElInputNumber } from "element-plus";
import { expect, it, vi } from "vitest";
import { api } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import StandardSubmissions from "./standard-submissions.vue";

vi.mock("@utils", () => ({ request: vi.fn() }));
vi.mock("../assessment/review-ui", () => ({ actionReason: vi.fn() }));
vi.mock("../archive/intake", () => ({
  api: vi.fn(),
  newKey: () => "receipt-key",
  sha256: async () => "receipt-digest",
}));

it("registers the original acceptance receipt without claiming a final result", async () => {
  const base = "/integration/standard-submissions";
  const item = {
    id: 9,
    warehouse_id: 3,
    channel_ref: "FIXTURE",
    organisation_ref: "HOSP",
    package_sha256: "file-digest",
    status: "submitted",
    revision: 2,
    dispatch_ref: "SEND-01",
    warehouse_snapshot: { row_count: 5, business_on: "2026-11-01", bundle_id: 4 },
  };
  const page = { items: [item], has_more: false, can_operate: false, can_review: true };
  const detail = { ...item, is_owner: false, can_operate: false, can_review: true, history: [] };
  vi.mocked(api)
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce(detail)
    .mockResolvedValueOnce({ id: 11 })
    .mockResolvedValueOnce({
      ...detail,
      status: "accepted",
      revision: 3,
      history: [
        {
          id: 11,
          kind: "acceptance",
          to_status: "accepted",
          external_ref: "ACK-01",
          occurred_at: "2026-12-10T01:30:00Z",
          evidence: { reported_rows: 0 },
        },
      ],
    })
    .mockResolvedValueOnce(page);
  const view = mount(StandardSubmissions, {
    global: { plugins: [ElementPlus], stubs: { ElTable: false } },
  });
  await flushPromises();
  const details = view.findAll("button").find((button) => button.text() === "详情");
  expect(details).toBeDefined();
  await details?.trigger("click");
  await flushPromises();
  expect(view.text()).toContain("登记省端接收回执");
  await view.get('input[maxlength="120"]').setValue("ACK-01");
  view.getComponent(ElDatePicker).vm.$emit("update:modelValue", "2026-12-10T09:30:00");
  view.getComponent(ElInputNumber).vm.$emit("update:modelValue", 0);
  const input = view.get('input[type="file"]');
  const file = new File(["original receipt"], "receipt.bin");
  Object.defineProperty(file, "arrayBuffer", { value: async () => new ArrayBuffer(file.size) });
  Object.defineProperty(input.element, "files", { value: [file] });
  await input.trigger("change");
  await view.get("form").trigger("submit");
  await flushPromises();

  expect(api).toHaveBeenCalledWith(base + "/9/receipts/acceptance", {
    method: "post",
    params: {
      revision: 2,
      outcome: "accepted",
      receipt_ref: "ACK-01",
      dispatch_ref: "SEND-01",
      package_sha256: "file-digest",
      checksum: "receipt-digest",
      occurred_at: "2026-12-10T09:30:00+08:00",
      reported_rows: 0,
      artifact_name: "receipt.bin",
    },
    data: file,
    headers: { "Idempotency-Key": "receipt-key", "Content-Type": "application/octet-stream" },
  });
  expect(view.text()).toContain("省端记录数 0");
  expect(view.text()).toContain("登记省端最终反馈");
  expect(view.text()).toContain("暂无回执");
  view.unmount();
});

it("creates a correction from the submitted batch and uploads its own original", async () => {
  const base = "/integration/standard-submissions";
  const parent = {
    id: 9,
    warehouse_id: 3,
    channel_ref: "FIXTURE",
    organisation_ref: "HOSP",
    status: "completed",
    dispatch_ref: "SEND-01",
    warehouse_snapshot: { row_count: 5, business_on: "2026-11-01", bundle_id: 4 },
  };
  const correction = {
    ...parent,
    id: 12,
    warehouse_id: 6,
    status: "draft",
    dispatch_ref: null,
    amendment_kind: "correction",
    amendment_evidence: "CHECK-02",
    predecessor: parent,
    history: [],
  };
  const page = { items: [parent], has_more: false, can_operate: true, can_review: false };
  vi.mocked(api)
    .mockClear()
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ ...parent, can_operate: true, history: [] })
    .mockResolvedValueOnce(correction)
    .mockResolvedValueOnce(correction)
    .mockResolvedValueOnce(correction)
    .mockResolvedValueOnce({ ...page, items: [correction, parent] });
  const view = mount(StandardSubmissions, {
    attachTo: document.body,
    global: { plugins: [ElementPlus], stubs: { ElTable: false } },
  });
  await flushPromises();
  await view.findAll("button").find((button) => button.text() === "详情")?.trigger("click");
  await flushPromises();
  await view
    .findAll("button")
    .find((button) => button.text() === "发起补报或更正")
    ?.trigger("click");
  await flushPromises();

  const dialog = view.get('[role="dialog"]');
  view.getComponent(ElDialog).getComponent(ElInputNumber).vm.$emit("update:modelValue", 6);
  await dialog.get('input[maxlength="120"]').setValue("CHECK-02");
  await dialog.get('input[maxlength="250"]').setValue("修正源记录");
  const input = dialog.get('input[type="file"]');
  const file = new File(["corrected rows"], "correction.bin");
  Object.defineProperty(file, "arrayBuffer", { value: async () => new ArrayBuffer(file.size) });
  Object.defineProperty(input.element, "files", { value: [file] });
  await input.trigger("change");
  await dialog.get("form").trigger("submit");
  await flushPromises();

  expect(api).toHaveBeenNthCalledWith(3, base + "/9/amendments", {
    method: "post",
    data: {
      warehouse_id: 6,
      amendment_kind: "correction",
      amendment_evidence: "CHECK-02",
      reason: "修正源记录",
      package_name: "correction.bin",
      package_sha256: "receipt-digest",
      package_size: file.size,
    },
    headers: { "Idempotency-Key": "receipt-key" },
  });
  expect(api).toHaveBeenNthCalledWith(
    4,
    base + "/12/package",
    expect.objectContaining({ method: "put", data: file })
  );
  expect(api).toHaveBeenNthCalledWith(5, base + "/12");
  expect(view.text()).toContain("更正 · 证据 CHECK-02");
  view.unmount();
});

it("replays the selected historical batch and displays the provincial coverage limit", async () => {
  const base = "/integration/standard-submissions";
  const path = base + "/9/historical-runs";
  const batch = {
    id: 9,
    warehouse_id: 3,
    organisation_ref: "HOSP",
    channel_ref: "FIXTURE",
    status: "submitted",
    dispatch_ref: "SEND-01",
    warehouse_snapshot: { id: 3, row_count: 5, business_on: "2026-11-01", bundle_id: 4 },
  };
  const item = {
    id: 14,
    created_at: "2026-12-10T01:30:00Z",
    evidence: {
      reason: "复核历史转换",
      warehouse: batch.warehouse_snapshot,
      package_verified: true,
      receipts: [],
      province_limit: "no_verified_final_receipt",
      conversion: { status: "matched" },
    },
  };
  const replayPage = { items: [], has_more: false, can_replay: true };
  vi.mocked(actionReason).mockResolvedValueOnce("复核历史转换");
  vi.mocked(api)
    .mockClear()
    .mockResolvedValueOnce({ items: [batch], has_more: false })
    .mockResolvedValueOnce({ ...batch, can_review: true, history: [] })
    .mockResolvedValueOnce(replayPage)
    .mockResolvedValueOnce(item)
    .mockResolvedValueOnce({ ...replayPage, items: [item] });
  const view = mount(StandardSubmissions, {
    global: { plugins: [ElementPlus], stubs: { ElTable: false } },
  });
  await flushPromises();
  async function click(label: string) {
    const button = view.findAll("button").find((item) => item.text() === label);
    expect(button).toBeDefined();
    await button?.trigger("click");
    await flushPromises();
  }
  await click("详情");
  await click("历史复现");
  await click("按原版本重算");
  expect(api).toHaveBeenNthCalledWith(4, path, {
    method: "post",
    data: { reason: "复核历史转换" },
    headers: { "Idempotency-Key": "receipt-key" },
    timeout: 90_000,
  });
  expect(view.text()).toContain("运行 #14 · 院端重算一致");
  expect(view.text()).toContain("缺少可核验的省端最终处理回执，仅复现院端。");
  view.unmount();
});
