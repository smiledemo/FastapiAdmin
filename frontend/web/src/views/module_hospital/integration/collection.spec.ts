import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { expect, it, vi, beforeEach } from "vitest";
import { api, newKey } from "../archive/intake";
import Collection from "./collection.vue";
import Quality from "./quality.vue";
vi.mock("../archive/intake", () => ({ api: vi.fn(), newKey: vi.fn() }));
const global = { plugins: [ElementPlus] };
const stream = {
  id: 4,
  template: "SIM",
  fields: ["op"],
  watermark: { changed_at: "2026-11-01T00:00:00Z", event_id: 1 },
};
const page = (...items: unknown[]) => ({ items, has_more: false });
beforeEach(() => vi.resetAllMocks());
it("retains the request key after a lost replay response, then reconciles the attempt", async () => {
  const original = { id: 7, status: "succeeded", disposition: "committed", run_id: 15 };
  const attempt = { id: 8, replay_of_id: 7, status: "succeeded", disposition: "open", run_id: 16 };
  let retries = 0;
  let reconciled = false;
  let seq = 0;
  vi.mocked(newKey).mockImplementation(() => "retry-" + ++seq);
  vi.mocked(api).mockImplementation(async (path) => {
    if (path.endsWith("/collection-streams")) return page(stream);
    if (path.endsWith("/4")) return stream;
    if (path.endsWith("/batches"))
      return retries > 1
        ? page(
            {
              ...attempt,
              reconciliation: reconciled
                ? { outcome: "different", added: 1, missing: 2, changed: 3 }
                : null,
            },
            original
          )
        : page(original);
    if (path.endsWith("/7/replays")) {
      if (++retries === 1) throw Error();
      return attempt;
    }
    if (path.endsWith("/8/reconcile")) {
      reconciled = true;
      return { ...attempt, reconciliation: { outcome: "different" } };
    }
    return page();
  });
  const view = mount(Collection, { props: { quality: true }, global });
  const click = async (text: string) => {
    await view
      .findAll("button")
      .find((b) => b.text() === text)!
      .trigger("click");
    await flushPromises();
  };
  await flushPromises();
  await click("查看批次");
  await click("进入质控");
  expect(view.emitted("inspect")).toEqual([[4, 7]]);
  await view.get('input[placeholder^="重跑原因"]').setValue("核查差异");
  await click("按原区间重跑");
  expect(view.get('[role="alert"]').text()).toContain("未确认");
  await click("按原区间重跑");
  const requests = vi.mocked(api).mock.calls.filter(([p]) => p.endsWith("/replays"));
  expect(requests).toHaveLength(2);
  expect(requests[0]).toEqual(requests[1]);
  expect(requests[0]?.[1]?.data).toEqual({ request_key: "retry-1", reason: "核查差异" });
  await click("执行暂存对账");
  expect(view.text()).toContain("新增 1 · 缺失 2 · 变化 3");
  view.unmount();
});
it("scopes quality results to the selected batch and gates findings", async () => {
  const result = {
    id: 9,
    status: "rejected",
    rules_version: "V1",
    findings_available: true,
    results: [
      { id: "OP", unexpected_count: 1, element_count: 4, max_unexpected: 0, passed: false },
    ],
  };
  vi.mocked(api).mockImplementation(async (path) => {
    if (path.endsWith("/streams")) return page(stream);
    if (path.endsWith("/rules"))
      return page({ id: 5, status: "active", version: "V1", profile: { rules: [] } });
    if (path.endsWith("/runs")) return page(result);
    if (path.endsWith("/findings")) return page({ finding_ref: "ref-42", event_id: 42 });
    return page();
  });
  const view = mount(Quality, {
    props: { manage: false, findings: false, run: true, target: { stream: 4, batch: 7 } },
    global,
  });
  await flushPromises();
  expect(view.text()).toContain("异常 1 / 4");
  expect(view.text()).not.toContain("查看异常位置");
  expect(view.text()).not.toContain("编制新版本");
  await view.setProps({ findings: true });
  await view
    .findAll("button")
    .find((b) => b.text() === "查看异常位置")!
    .trigger("click");
  await flushPromises();
  expect(view.text()).toContain("ref-42");
  expect(api).toHaveBeenCalledWith("/integration/quality/batches/7/runs/9/findings", {
    params: { rule_id: "OP", offset: 0 },
  });
  view.unmount();
});
