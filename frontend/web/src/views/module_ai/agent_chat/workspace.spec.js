import { describe, expect, it, vi, afterEach } from "vitest";
import { defineComponent, h } from "vue";
import { shallowMount, flushPromises } from "@vue/test-utils";
import { buildProjectConversationGroups } from "./utils/projectConversationGroups";
import {
  createThreadDraftSession,
  createThreadDraftStore,
  DRAFT_THREAD_ID,
} from "./utils/thread_draft";
import { consumeSse } from "./utils/stream";

const { api, agents } = vi.hoisted(() => ({
  api: Object.fromEntries(
    ["projects", "threads", "history", "send", "stream", "updateThread", "createProject"].map(
      (key) => [key, vi.fn()]
    )
  ),
  agents: vi.fn(),
}));
vi.mock("./api", () => ({ chatWorkspaceApi: api }));
vi.mock("../agent_manage/api", () => ({ agentApi: { getAgents: agents } }));
vi.mock("@/store/modules/user.store", () => ({ useUserStore: () => ({ info: { id: 17 } }) }));
vi.mock("element-plus", () => ({
  ElMessage: { warning: vi.fn(), error: vi.fn(), success: vi.fn() },
}));
import { useAgentChatWorkspace } from "./useAgentChatWorkspace";
import ConversationNavSection from "./components/ConversationNavSection.vue";
import AgentChatComponent from "./components/AgentChatComponent.vue";

const wrappers = [];
afterEach(() => {
  wrappers.forEach((w) => w.unmount());
  wrappers.length = 0;
  vi.clearAllMocks();
  localStorage.clear();
});
function harness() {
  let workspace;
  wrappers.push(
    shallowMount(
      defineComponent({
        setup() {
          workspace = useAgentChatWorkspace();
          return () => h("div");
        },
      })
    )
  );
  return workspace;
}
const deferred = () => {
  let resolve;
  const promise = new Promise((r) => {
    resolve = r;
  });
  return { promise, resolve };
};
const snapshot = (id) => ({
  thread: { id, thread_id: id, agent_id: "agent", project_id: "project", title: id },
  history: [{ id, role: "assistant", content: id }],
  runs: [],
});
function defaults() {
  api.projects.mockResolvedValue({ projects: [] });
  api.threads.mockResolvedValue({ threads: [], has_more: false });
  api.updateThread.mockResolvedValue({});
  api.stream.mockResolvedValue();
  api.history.mockImplementation((id) => Promise.resolve(snapshot(id)));
  agents.mockResolvedValue({ agents: [{ id: "agent", name: "Agent" }] });
}

describe("迁移的项目对话导航", () => {
  it("按项目分组，置顶优先，运行优先于未读标记", () => {
    const { groups, otherConversations } = buildProjectConversationGroups(
      [{ id: "p", selection_status: "selectable" }],
      [
        { id: "1", project_id: "p", created_at: "2026-01-02", thread_status: "ready" },
        {
          id: "2",
          project_id: "p",
          created_at: "2026-01-01",
          is_pinned: true,
          thread_status: "loading",
        },
        { id: "3", project_id: "unknown" },
      ]
    );
    expect(groups[0].conversations.map((c) => c.id)).toEqual(["2", "1"]);
    expect(groups[0].threadStatus).toBe("loading");
    expect(otherConversations[0].id).toBe("3");
  });
  it("项目内对话先显示5条，可分批展开", async () => {
    const wrapper = shallowMount(ConversationNavSection, {
      props: {
        projects: [{ id: "p", name: "项目", selection_status: "selectable" }],
        chatsList: Array.from({ length: 8 }, (_, i) => ({ id: String(i), project_id: "p" })),
      },
    });
    wrappers.push(wrapper);
    await wrapper.find(".project-select").trigger("click");
    expect(wrapper.findAll("conversation-nav-item-stub")).toHaveLength(5);
    await wrapper.find(".show-more").trigger("click");
    expect(wrapper.findAll("conversation-nav-item-stub")).toHaveLength(8);
  });
});

describe("草稿与会话切换", () => {
  it("草稿按用户与线程隔离", () => {
    const one = createThreadDraftStore(localStorage, "17"),
      two = createThreadDraftStore(localStorage, "99");
    one.write("thread", "私有草稿");
    expect(two.read("thread")).toBe("");
    const session = createThreadDraftSession(one, "thread");
    expect(session.switchThread("next", "保留旧草稿")).toBe("");
    expect(session.switchThread("thread", "新的草稿")).toBe("保留旧草稿");
  });
  it("初始化不会清除尚未发送的新对话草稿", () => {
    createThreadDraftStore(localStorage, "17").write(DRAFT_THREAD_ID, "待发送");
    expect(harness().state.prompt).toBe("待发送");
  });
  it("较慢的旧会话响应不能覆盖新会话", async () => {
    defaults();
    const old = deferred();
    api.history.mockImplementation((id) =>
      id === "old" ? old.promise : Promise.resolve(snapshot(id))
    );
    const workspace = harness();
    const pending = workspace.selectThread("old");
    await workspace.selectThread("new");
    old.resolve(snapshot("old"));
    await pending;
    expect(workspace.state.threadId).toBe("new");
    expect(workspace.state.messages[0].content).toBe("new");
  });
  it("提交结果未知时重试原请求 ID 和原消息", async () => {
    defaults();
    api.send.mockRejectedValueOnce(new Error("网络断开")).mockResolvedValueOnce({});
    const workspace = harness();
    Object.assign(workspace.state, { agentId: "agent", projectId: "project", prompt: "原始问题" });
    await workspace.send();
    const first = api.send.mock.calls[0][0];
    expect(workspace.state.pendingIntent.request_id).toBe(first.request_id);
    workspace.state.prompt = "后来输入";
    await workspace.send(true);
    expect(api.send.mock.calls[1][0]).toEqual(first);
    expect(workspace.state.pendingIntent).toBeNull();
  });
});

describe("SSE 分块重放", () => {
  it("处理跨字节 UTF-8、CRLF、心跳和多个事件", async () => {
    const bytes = new TextEncoder().encode(
      ': heartbeat\r\n\r\nid: 1-0\r\nevent: chunk\r\ndata: {"text":"你好"}\r\n\r\nevent: end\ndata: {"status":"completed"}\n\n'
    );
    const stream = new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 3) controller.enqueue(bytes.slice(i, i + 3));
        controller.close();
      },
    });
    const events = [];
    await consumeSse(stream, (event) => events.push(event));
    expect(events).toEqual([
      { id: "1-0", event: "chunk", data: { text: "你好" } },
      { id: "", event: "end", data: { status: "completed" } },
    ]);
  });
  it("畸形事件会报告错误，而不是静默丢失消息", async () => {
    const stream = new ReadableStream({
      start(c) {
        c.enqueue(new TextEncoder().encode("data: invalid\n\n"));
        c.close();
      },
    });
    await expect(consumeSse(stream, () => {})).rejects.toThrow();
  });
});

it("排队输入不会穿插进上一次回复，审批恢复归并到原请求", async () => {
  const { orderedHistory } = await import("./utils/stream");
  const runs = [
    { id: "run-1", status: "completed" },
    { id: "queued", status: "pending" },
    { id: "resume", status: "completed", resumed_from_run_id: "run-1" },
  ];
  const ordered = orderedHistory(
    [
      { id: "user-1", role: "user", run_id: "run-1" },
      { id: "queued-user", role: "user", run_id: "queued" },
      { id: "answer-1", role: "assistant", run_id: "run-1" },
      { id: "resumed-answer", role: "assistant", run_id: "resume" },
    ],
    runs
  );
  expect(ordered.map((m) => m.id)).toEqual(["user-1", "answer-1", "resumed-answer"]);
});

describe("工作台空白页与消息操作", () => {
  function chat(workspace) {
    const wrapper = shallowMount(AgentChatComponent, {
      props: { workspace },
      global: {
        stubs: Object.fromEntries(
          [
            "ElButton",
            "ElSelect",
            "ElOption",
            "ElInput",
            "ElAlert",
            "ElRadioGroup",
            "ElRadioButton",
            "ElSlider",
          ].map((name) => [name, true])
        ),
      },
    });
    wrappers.push(wrapper);
    return wrapper;
  }
  it("空白页不显示回到最新消息，长历史向上滚动后才出现", async () => {
    const workspace = harness();
    const wrapper = chat(workspace);
    const log = wrapper.find('[role="log"]');
    Object.defineProperty(log.element, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(log.element, "clientHeight", { value: 100, configurable: true });
    await log.trigger("scroll");
    expect(wrapper.find(".jump-bottom").exists()).toBe(false);
    workspace.state.messages.push({ id: "m", role: "assistant", content: "历史消息" });
    await flushPromises();
    log.element.scrollTop = 0;
    await log.trigger("scroll");
    expect(wrapper.find(".jump-bottom").exists()).toBe(true);
  });
  it("示例卡片只填写输入框，保留用户编辑和发送的控制", async () => {
    const workspace = harness();
    const wrapper = chat(workspace);
    expect(wrapper.findAll(".suggestion-card")).toHaveLength(3);
    await wrapper.find(".suggestion-card").trigger("click");
    await flushPromises();
    expect(workspace.state.prompt).toContain("请帮我分析");
    expect(api.send).not.toHaveBeenCalled();
  });
});
