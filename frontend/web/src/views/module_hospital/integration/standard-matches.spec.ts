import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { expect, it, vi } from "vitest";
import { actionReason } from "../assessment/review-ui";
import { api } from "../archive/intake";
import StandardMatches from "./standard-matches.vue";

vi.mock("../assessment/review-ui", () => ({ actionReason: vi.fn() }));
vi.mock("../archive/intake", () => ({
  api: vi.fn(),
  newKey: () => "match-key",
  sha256: async () => "file-sha",
}));

it("shows a verified warehouse count while provincial details are unavailable", async () => {
  const base = "/integration/standard-submissions/17/matches";
  const run = { id: 9, mode: "warehouse_only", created_at: "2026-12-10T09:30:00Z" };
  vi.mocked(actionReason).mockResolvedValueOnce("核对院端");
  vi.mocked(api)
    .mockResolvedValueOnce({
      alignment: { organisation_ref: "HOSP", business_on: "2026-11-01", table_key: "visits" },
      primary_key: ["visit-key"],
      warehouse_rows: 12,
      receipt: null,
    })
    .mockResolvedValueOnce({ items: [], has_more: false })
    .mockResolvedValueOnce(run)
    .mockResolvedValueOnce({
      items: [],
      has_more: false,
      summary: { hospital_rows: 12, province_rows: null, finding_count: 0 },
    })
    .mockResolvedValueOnce({ items: [run], has_more: false });

  const view = mount(StandardMatches, {
    props: { submissionId: 17 },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  expect(view.text()).toContain("省端最终反馈尚未登记");
  expect(view.find('input[type="file"]').exists()).toBe(false);
  const verify = view.findAll("button").find((button) => button.text() === "核验院端快照");
  expect(verify).toBeDefined();
  await verify?.trigger("click");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    base,
    expect.objectContaining({
      method: "post",
      data: { mode: "warehouse_only", reason: "核对院端" },
    })
  );
  expect(view.text()).toContain("院端 12 行");
  expect(view.text()).toContain("省端明细待取得");
  view.unmount();
});

it("imports provincial detail as JSON and displays only the returned finding positions", async () => {
  const base = "/integration/standard-submissions/18/matches";
  const run = { id: 10, mode: "province_detail", created_at: "2026-12-10T09:31:00Z" };
  vi.mocked(api).mockClear();
  vi.mocked(api)
    .mockResolvedValueOnce({
      alignment: { organisation_ref: "HOSP", business_on: "2026-11-01", table_key: "visits" },
      primary_key: ["visit-key"],
      fields: ["visit-key", "amount"],
      warehouse_rows: 2,
      receipt: { id: 22, artifact_sha256: "receipt-sha" },
    })
    .mockResolvedValueOnce({ items: [], has_more: false })
    .mockResolvedValueOnce(run)
    .mockResolvedValueOnce({
      items: [
        {
          kind: "field_difference",
          hospital_rows: [1],
          province_rows: [2],
          fields: ["amount"],
          field_count: 1,
          field_errors: [],
          field_error_count: 0,
        },
      ],
      has_more: false,
      summary: {
        hospital_rows: 2,
        province_rows: 2,
        finding_count: 1,
        groups: { field_difference: 1 },
      },
    })
    .mockResolvedValueOnce({ items: [run], has_more: false });
  const view = mount(StandardMatches, {
    props: { submissionId: 18 },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  const file = new File(
    ['{"rows":[{"visit-key":"synthetic-sensitive-value"}]}'],
    "province-details.json"
  );
  Object.defineProperty(file, "arrayBuffer", { value: async () => new ArrayBuffer(file.size) });
  const input = view.get('input[type="file"]');
  Object.defineProperty(input.element, "files", { value: [file] });
  await input.trigger("change");
  await view.get("form").trigger("submit");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    base,
    expect.objectContaining({
      method: "post",
      data: file,
      headers: { "Idempotency-Key": "match-key", "Content-Type": "application/json" },
    })
  );
  expect(view.text()).toContain("省端明细 2 行");
  expect(view.text()).toContain("字段差异 1 组");
  expect(view.text()).not.toContain("synthetic-sensitive-value");

  const replay = {
    ...run,
    id: 11,
    parameters: { replay_of: run.id, replay_result: "matched" },
  };
  vi.mocked(api)
    .mockResolvedValueOnce(replay)
    .mockResolvedValueOnce({
      items: [],
      has_more: false,
      summary: { hospital_rows: 2, province_rows: 2, finding_count: 1 },
    })
    .mockResolvedValueOnce({ items: [replay, run], has_more: false });
  const replayButton = view
    .findAll("button")
    .find((button) => button.text() === "用已选择的原明细复现本轮");
  expect(replayButton).toBeDefined();
  await replayButton?.trigger("click");
  await flushPromises();
  expect(api).toHaveBeenCalledWith(
    base,
    expect.objectContaining({ method: "post", data: file, params: { replay_of: run.id } })
  );
  expect(view.text()).toContain("复现原运行 #10 · 结果一致");
  view.unmount();
});
