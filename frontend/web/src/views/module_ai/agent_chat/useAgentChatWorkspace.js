import { reactive, onBeforeUnmount } from "vue";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/store/modules/user.store";
import { agentApi } from "../agent_manage/api";
import { chatWorkspaceApi as api } from "./api";
import {
  createThreadDraftSession,
  createThreadDraftStore,
  DRAFT_THREAD_ID,
} from "./utils/thread_draft";
import { messageText, running } from "./utils/stream";

export function useAgentChatWorkspace({ onThreadChange = () => {} } = {}) {
  const user = useUserStore();
  const draftStore = createThreadDraftStore(globalThis.localStorage, String(user.info.id));
  const drafts = createThreadDraftSession(draftStore);
  const state = reactive({
    projects: [],
    threads: [],
    agents: [],
    threadId: "",
    currentThread: null,
    agentId: "",
    projectId: "",
    messages: [],
    runs: [],
    liveMessages: {},
    activities: [],
    prompt: draftStore.read(DRAFT_THREAD_ID),
    modelSpec: "",
    approvalMode: "default",
    attachments: [],
    sending: false,
    uploading: false,
    loading: false,
    projectsLoading: false,
    projectsError: "",
    error: "",
    streamError: "",
    hasMore: false,
    loadingMore: false,
    search: "",
    projectPendingId: "",
    pendingIntent: null,
  });
  let disposed = false,
    generation = 0,
    controller,
    refreshTimer,
    navigationTimer;
  let navigationGeneration = 0,
    activeStream = "",
    projectIntent;
  const cursors = new Map();
  const report = (e, fallback) => {
    if (!disposed) ElMessage.error(e?.message || fallback);
  };
  function savePrompt(value) {
    state.prompt = value;
    drafts.saveInput(value);
  }
  async function refreshProjects() {
    state.projectsLoading = true;
    state.projectsError = "";
    try {
      state.projects = (await api.projects()).projects || [];
    } catch (e) {
      state.projectsError = e.message || "项目加载失败";
    } finally {
      state.projectsLoading = false;
    }
  }
  async function refreshThreads(more = false) {
    const ticket = ++navigationGeneration;
    const query = state.search;
    state.loadingMore = more;
    try {
      const result = await api.threads({
        q: query,
        offset: more ? state.threads.length : 0,
        limit: 30,
      });
      if (disposed || ticket !== navigationGeneration || query !== state.search) return;
      const items = result.threads || [];
      state.threads = more
        ? [...new Map([...state.threads, ...items].map((t) => [t.id, t])).values()]
        : items;
      state.hasMore = Boolean(result.has_more);
    } catch (e) {
      report(e, "加载对话导航失败");
    } finally {
      if (ticket === navigationGeneration) state.loadingMore = false;
    }
  }
  async function refreshNavigation() {
    await Promise.all([refreshProjects(), refreshThreads()]);
  }
  function detach() {
    generation += 1;
    cursors.clear();
    controller?.abort();
    controller = null;
    activeStream = "";
    clearTimeout(refreshTimer);
  }
  function resetConversation() {
    state.currentThread = null;
    state.messages = [];
    state.runs = [];
    state.liveMessages = {};
    state.activities = [];
    state.attachments = [];
    state.error = "";
    state.streamError = "";
    state.pendingIntent = null;
    state.loading = false;
  }
  function newConversation(projectId = "") {
    if (state.sending || state.uploading || state.pendingIntent) {
      ElMessage.warning("请先完成或重试当前提交，再切换对话");
      return;
    }
    detach();
    state.prompt = drafts.switchThread("", state.prompt);
    state.threadId = "";
    resetConversation();
    state.projectId = projectId || state.projectId || state.projects[0]?.id || "";
    onThreadChange("");
  }
  async function selectThread(threadId) {
    if (!threadId || (state.threadId === threadId && state.currentThread)) return;
    if (state.sending || state.uploading || state.pendingIntent) {
      ElMessage.warning("请先完成或重试当前提交，再切换对话");
      return;
    }
    detach();
    state.prompt = drafts.switchThread(threadId, state.prompt);
    state.threadId = threadId;
    resetConversation();
    const ticket = generation;
    state.loading = true;
    try {
      await loadHistory(threadId, ticket);
      if (ticket !== generation) return;
      onThreadChange(threadId);
      await api.updateThread(threadId, { viewed: true });
      void refreshThreads();
    } catch (e) {
      if (ticket === generation) state.error = e.message || "加载对话失败";
    } finally {
      if (ticket === generation) state.loading = false;
    }
  }
  async function loadHistory(threadId = state.threadId, ticket = generation) {
    const result = await api.history(threadId);
    if (disposed || ticket !== generation || threadId !== state.threadId) return;
    state.currentThread = result.thread;
    state.messages = result.history || [];
    state.runs = result.runs || [];
    state.agentId = result.thread.agent_id;
    state.projectId = result.thread.project_id;
    const active = state.runs.find((r) => r.status === "running") || state.runs.find(running);
    if (active) {
      followRun(active.id, ticket);
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(
        () =>
          loadHistory(threadId, ticket).catch((e) => {
            if (ticket === generation) {
              state.streamError = e.message;
              scheduleRetry(threadId, ticket);
            }
          }),
        2000
      );
    } else {
      controller?.abort();
      activeStream = "";
      state.liveMessages = {};
      state.activities = state.runs.flatMap((r) => r.trace || []);
      void refreshThreads();
    }
  }
  function scheduleRetry(threadId, ticket) {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => {
      if (!disposed && ticket === generation)
        void loadHistory(threadId, ticket).catch(() => scheduleRetry(threadId, ticket));
    }, 3000);
  }
  function followRun(runId, ticket) {
    if (activeStream === runId) return;
    controller?.abort();
    controller = new AbortController();
    activeStream = runId;
    const signal = controller.signal;
    void api
      .stream(runId, {
        signal,
        afterSeq: cursors.get(runId) || "0-0",
        onEvent: ({ event, id, data }) => {
          if (ticket !== generation || signal.aborted) return;
          if (id) cursors.set(runId, id);
          if (event === "end") {
            activeStream = "";
            void loadHistory(state.threadId, ticket).catch(() =>
              scheduleRetry(state.threadId, ticket)
            );
            return;
          }
          const payload = data.payload || {};
          if (
            data.event === "token" &&
            (!payload.thread_id || payload.thread_id === state.threadId)
          ) {
            if (!["ai", "AIMessageChunk", "assistant"].includes(payload.role)) return;
            const key = payload.message_id || runId;
            state.liveMessages[key] = {
              id: key,
              role: "assistant",
              content: (state.liveMessages[key]?.content || "") + messageText(payload.content),
              run_id: runId,
              streaming: true,
            };
          } else if (data.event === "state") {
            const run = state.runs.find((item) => item.id === runId);
            if (run) run.state = payload;
          } else if (data.event === "activity") {
            state.activities.push(payload);
            if (state.activities.length > 200) state.activities.shift();
          }
          state.streamError = "";
        },
      })
      .catch((e) => {
        if (!signal.aborted && ticket === generation)
          state.streamError = e.message || "实时连接中断，正在恢复历史记录";
      })
      .finally(() => {
        if (activeStream === runId && !signal.aborted) activeStream = "";
      });
  }
  async function initialize({ threadId = "", agentId = "", projectId = "" } = {}) {
    state.agentId = agentId;
    state.projectId = projectId;
    try {
      const result = await agentApi.getAgents();
      state.agents = result.agents || [];
      if (!state.agentId) state.agentId = state.agents[0]?.slug || state.agents[0]?.id || "";
      await refreshNavigation();
      if (!state.projectId) state.projectId = state.projects[0]?.id || "";
      if (threadId) await selectThread(threadId);
    } catch (e) {
      state.error = e.message || "初始化对话工作台失败";
    }
    const tick = async () => {
      if (disposed) return;
      if (!document.hidden) await refreshThreads();
      if (!disposed) navigationTimer = setTimeout(tick, 10000);
    };
    if (!disposed) navigationTimer = setTimeout(tick, 10000);
  }
  async function send(retry = false) {
    if (state.sending || state.uploading) return;
    if (!retry && state.pendingIntent) {
      ElMessage.warning("上次提交结果尚未确认，请点击重试以避免重复消息");
      return;
    }
    if (!retry && (!state.prompt.trim() || !state.agentId || !state.projectId)) {
      ElMessage.warning("请选择智能体和项目，并输入消息");
      return;
    }
    if (!retry && state.runs.some((r) => r.status === "interrupted" && !r.resumed_by_run_id)) {
      ElMessage.warning("请先处理工具审批");
      return;
    }
    const intent = retry
      ? state.pendingIntent
      : {
          request_id: crypto.randomUUID(),
          thread_id: state.threadId || crypto.randomUUID(),
          agent_slug: state.agentId,
          project_id: state.projectId,
          prompt: state.prompt.trim(),
          model_spec: state.modelSpec || null,
          tool_approval_mode: state.approvalMode,
          attachments: state.attachments.map((a) => a.path),
          image_content: state.attachments.find((a) => a.image_content)?.image_content || null,
          queue_policy: "enqueue",
        };
    if (!intent) return;
    state.pendingIntent = intent;
    state.sending = true;
    state.error = "";
    try {
      await api.send(intent);
      if (disposed) {
        draftStore.remove(state.threadId || DRAFT_THREAD_ID);
        return;
      }
      if (!state.threadId) {
        state.threadId = intent.thread_id;
        drafts.clearDraftThread();
        state.prompt = drafts.switchThread(intent.thread_id, "");
      }
      savePrompt("");
      state.attachments = [];
      state.pendingIntent = null;
      onThreadChange(intent.thread_id);
      await loadHistory();
      void refreshThreads();
    } catch (e) {
      state.error = e.message || "提交失败，请重试";
      // 已有明确的 4xx 拒绝不会创建请求，可允许用户编辑后重新提交。
      const status = e.response?.status || e.status;
      if (status >= 400 && status < 500) state.pendingIntent = null;
    } finally {
      state.sending = false;
    }
  }
  async function cancelRun(runId) {
    try {
      await api.cancel(runId);
      await loadHistory();
    } catch (e) {
      report(e, "停止运行失败");
    }
  }
  const resumeIds = new Map();
  async function review(runId, decisions) {
    if (state.sending) return;
    state.sending = true;
    const intentKey = JSON.stringify([runId, decisions]);
    const requestId = resumeIds.get(intentKey) || crypto.randomUUID();
    resumeIds.set(intentKey, requestId);
    try {
      await api.resume(runId, { request_id: requestId, decisions });
      resumeIds.delete(intentKey);
      await loadHistory();
    } catch (e) {
      report(e, "工具审批失败");
    } finally {
      state.sending = false;
    }
  }
  async function uploadFiles(files) {
    if (!state.projectId) {
      ElMessage.warning("请先选择项目");
      return;
    }
    if (state.uploading || state.sending || state.pendingIntent) return;
    state.uploading = true;
    try {
      for (const file of files) {
        if (state.attachments.length >= 20) {
          ElMessage.warning("最多添加20个附件");
          break;
        }
        if (file.size > 10 * 1024 * 1024) {
          ElMessage.warning(`${file.name} 超过10MB限制`);
          continue;
        }
        const result = await api.upload(state.projectId, file);
        state.attachments.push(result);
      }
    } catch (e) {
      report(e, "附件上传失败");
    } finally {
      state.uploading = false;
    }
  }
  async function createProject(name, mode = "managed", path = null) {
    const intent = JSON.stringify([name, mode, path]);
    if (projectIntent?.intent !== intent)
      projectIntent = { intent, requestId: crypto.randomUUID() };
    const result = await api.createProject({
      name,
      mode,
      path,
      request_id: projectIntent.requestId,
    });
    projectIntent = null;
    await refreshProjects();
    if (!state.threadId) state.projectId = result.id;
    return result;
  }
  async function renameProject({ projectId, name }) {
    state.projectPendingId = projectId;
    try {
      await api.renameProject(projectId, name);
      await refreshProjects();
    } catch (e) {
      report(e, "重命名失败");
    } finally {
      state.projectPendingId = "";
    }
  }
  async function deleteProject(projectId) {
    state.projectPendingId = projectId;
    try {
      await api.deleteProject(projectId);
      if (state.projectId === projectId) {
        newConversation("");
        state.projectId = "";
      }
      await refreshNavigation();
      if (!state.projectId) state.projectId = state.projects[0]?.id || "";
    } catch (e) {
      report(e, "删除项目失败");
    } finally {
      state.projectPendingId = "";
    }
  }
  async function deleteThread(threadId) {
    try {
      await api.deleteThread(threadId);
      if (state.threadId === threadId) newConversation(state.projectId);
      await refreshThreads();
    } catch (e) {
      report(e, "删除对话失败");
    }
  }
  async function renameThread({ threadId, title }) {
    try {
      await api.updateThread(threadId, { title });
      if (state.threadId === threadId && state.currentThread) state.currentThread.title = title;
      await refreshThreads();
    } catch (e) {
      report(e, "重命名失败");
    }
  }
  async function togglePin(thread) {
    try {
      await api.updateThread(thread.id, { is_pinned: !thread.is_pinned });
      await refreshThreads();
    } catch (e) {
      report(e, "置顶失败");
    }
  }
  onBeforeUnmount(() => {
    disposed = true;
    detach();
    clearTimeout(navigationTimer);
    drafts.saveInput(state.prompt);
  });
  return {
    state,
    initialize,
    selectThread,
    newConversation,
    refreshProjects,
    refreshThreads,
    refreshNavigation,
    loadHistory,
    send,
    savePrompt,
    cancelRun,
    review,
    uploadFiles,
    createProject,
    renameProject,
    deleteProject,
    deleteThread,
    renameThread,
    togglePin,
  };
}
