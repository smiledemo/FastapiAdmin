<script setup>
import { computed, nextTick, ref, watch, onMounted, onBeforeUnmount } from "vue";
import { ElMessage } from "element-plus";
import WorkspaceIcon from "./WorkspaceIcon.vue";
import MarkdownPreview from "../../extensions/components/MarkdownPreview.vue";
import ModelSelector from "../../agent_manage/ModelSelector.vue";
import { chatWorkspaceApi as api } from "../api";
import { messageText, running, orderedHistory } from "../utils/stream";

const props = defineProps({ workspace: { type: Object, required: true } });
const emit = defineEmits(["create-project"]);
const s = computed(() => props.workspace.state);
const panel = ref(""),
  filePath = ref(""),
  files = ref([]),
  filePreview = ref(null),
  fileLoading = ref(false),
  fileError = ref("");
const maximized = ref(false),
  panelWidth = ref(380),
  messagesElement = ref(null),
  fileInput = ref(null),
  stickToBottom = ref(true);
const decisions = ref({});
const composerInput = ref(null);
const composerDock = ref(null);
const composerHeight = ref(220);
const selectedAgent = computed(() =>
  s.value.agents.find((a) => (a.slug || a.id) === s.value.agentId)
);
const selectedProject = computed(() => s.value.projects.find((p) => p.id === s.value.projectId));
const suggestions = [
  {
    icon: "sparkles",
    title: "梳理一个问题",
    description: "理清背景，找到关键与下一步",
    prompt: "请帮我分析下面这个问题，梳理背景、关键因素和可执行的建议：\n\n",
  },
  {
    icon: "file",
    title: "整理一份资料",
    description: "提取重点，让信息更有条理",
    prompt: "请帮我整理以下资料，提炼核心观点、关键信息和待确认的问题：\n\n",
  },
  {
    icon: "check",
    title: "规划一项任务",
    description: "拆解目标，形成可执行的计划",
    prompt: "请帮我为以下目标制定执行计划，明确任务步骤、优先级和预期产出：\n\n",
  },
];
async function useSuggestion(prompt) {
  props.workspace.savePrompt(prompt);
  await nextTick();
  composerInput.value?.focus?.();
}
let messageResizeObserver;
onMounted(() => {
  if (typeof ResizeObserver !== "undefined" && messagesElement.value) {
    messageResizeObserver = new ResizeObserver(() => {
      if (composerDock.value)
        composerHeight.value = Math.ceil(composerDock.value.getBoundingClientRect().height);
      scrollChanged();
    });
    messageResizeObserver.observe(messagesElement.value);
    if (composerDock.value) messageResizeObserver.observe(composerDock.value);
  }
});
onBeforeUnmount(() => messageResizeObserver?.disconnect());
const activeRuns = computed(() => s.value.runs.filter(running));
const approvalRuns = computed(() =>
  s.value.runs.filter((r) => r.status === "interrupted" && !r.resumed_by_run_id)
);
const lastRun = computed(() => s.value.runs.at(-1));
const liveMessages = computed(() => Object.values(s.value.liveMessages));
const visibleMessages = computed(() => orderedHistory(s.value.messages, s.value.runs));
const locked = computed(() =>
  Boolean(
    s.value.threadId ||
    s.value.attachments.length ||
    s.value.pendingIntent ||
    s.value.sending ||
    s.value.uploading
  )
);
const activities = computed(() =>
  s.value.activities.filter((entry) => entry.method === "tools" || entry.method === "tasks")
);
const copy = async (text) => {
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制");
  } catch {
    ElMessage.error("复制失败，请手动选择文本复制");
  }
};
function inputKey(event) {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    void props.workspace.send();
  }
}
function scrollChanged() {
  const element = messagesElement.value;
  if (element)
    stickToBottom.value = element.scrollHeight - element.scrollTop - element.clientHeight < 100;
}
async function scrollToBottom() {
  await nextTick();
  const element = messagesElement.value;
  if (element) element.scrollTop = element.scrollHeight;
}
watch(
  () => [s.value.messages.length, liveMessages.value.map((m) => m.content).join("")],
  () => {
    if (stickToBottom.value) void scrollToBottom();
  }
);
watch(
  () => s.value.threadId,
  () => {
    panel.value = "";
    filePath.value = "";
    filePreview.value = null;
    files.value = [];
    fileError.value = "";
    decisions.value = {};
    stickToBottom.value = true;
  }
);
async function loadFiles(path = "") {
  if (!s.value.threadId) return;
  const threadId = s.value.threadId;
  fileLoading.value = true;
  fileError.value = "";
  filePath.value = path;
  filePreview.value = null;
  try {
    const result = await api.files(threadId, path);
    if (threadId === s.value.threadId && filePath.value === path)
      files.value = result.entries || [];
  } catch (e) {
    if (threadId === s.value.threadId) fileError.value = e.message || "读取文件列表失败";
  } finally {
    if (threadId === s.value.threadId) fileLoading.value = false;
  }
}
async function previewFile(file) {
  if (file.is_dir) return loadFiles(file.path);
  const threadId = s.value.threadId;
  fileLoading.value = true;
  try {
    const result = await api.file(threadId, file.path);
    if (threadId === s.value.threadId) filePreview.value = result;
  } catch (e) {
    ElMessage.error(e.message || "预览文件失败");
  } finally {
    if (threadId === s.value.threadId) fileLoading.value = false;
  }
}
async function downloadFile() {
  try {
    const blob = await api.download(s.value.threadId, filePreview.value.path);
    const url = URL.createObjectURL(blob),
      anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filePreview.value.path.split("/").at(-1);
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    ElMessage.error(e.message || "下载失败");
  }
}
function togglePanel(name) {
  panel.value = panel.value === name ? "" : name;
  if (panel.value === "files") void loadFiles();
}
function review(run, all) {
  const actions = run.interrupts?.[0]?.action_requests || [];
  if (!all && actions.some((_, index) => !decisions.value[`${run.id}:${index}`])) {
    ElMessage.warning("请选择每项工具操作的审批结果");
    return;
  }
  const selected = actions.map((_, index) => ({
    type: all || decisions.value[`${run.id}:${index}`] || "approve",
  }));
  return props.workspace.review(run.id, selected);
}
const statusLabel = (status) =>
  ({
    pending: "等待执行",
    running: "生成中",
    cancel_requested: "正在停止",
    cancelled: "已停止",
    completed: "已完成",
    interrupted: "等待审批",
    failed: "执行失败",
  })[status] || status;
const pretty = (value) => JSON.stringify(value, null, 2);
defineExpose({ scrollToBottom });
</script>
<template>
  <section
    class="agent-chat-component"
    :class="{ 'with-panel': panel, maximized: panel && maximized }"
    @dragover.prevent
    @drop.prevent="workspace.uploadFiles(Array.from($event.dataTransfer.files))"
  >
    <header class="agent-chat-header">
      <div class="chat-heading">
        <slot name="header-left" />
        <div class="chat-heading-copy">
          <div class="chat-breadcrumb">
            <WorkspaceIcon :name="selectedProject ? 'folder' : 'chat'" :size="13" /><span>{{
              selectedProject?.name || "个人工作空间"
            }}</span
            ><span class="breadcrumb-separator">/</span
            ><span>{{ selectedAgent?.name || "智能助手" }}</span>
          </div>
          <strong>{{ s.currentThread?.title || "新的对话" }}</strong>
        </div>
        <span
          class="session-status"
          :class="{ busy: activeRuns.length, review: approvalRuns.length }"
          ><span class="status-dot" />{{
            approvalRuns.length
              ? "待你确认"
              : activeRuns.length
                ? "正在处理"
                : s.threadId
                  ? "已保存"
                  : "草稿"
          }}</span
        >
      </div>
      <div class="chat-header-actions">
        <div v-if="s.threadId" class="panel-action-group">
          <ElButton
            text
            :class="{ active: panel === 'state' }"
            aria-label="会话状态"
            :aria-pressed="panel === 'state'"
            @click="togglePanel('state')"
            ><WorkspaceIcon name="settings" :size="16" /><span>状态</span></ElButton
          >
          <ElButton
            text
            :class="{ active: panel === 'files' }"
            aria-label="项目文件"
            :aria-pressed="panel === 'files'"
            @click="togglePanel('files')"
            ><WorkspaceIcon name="files" :size="16" /><span>文件</span></ElButton
          >
          <ElButton
            text
            :class="{ active: panel === 'activity' }"
            aria-label="执行过程"
            :aria-pressed="panel === 'activity'"
            @click="togglePanel('activity')"
            ><WorkspaceIcon name="file" :size="16" /><span>执行过程</span></ElButton
          >
        </div>
        <slot name="header-right" />
      </div>
    </header>
    <div class="chat-workspace-body">
      <main
        class="chat-main-column"
        :style="{ '--workspace-composer-height': `${composerHeight}px` }"
      >
        <div
          ref="messagesElement"
          class="agent-message-list"
          role="log"
          aria-label="对话消息"
          :aria-busy="s.loading"
          @scroll="scrollChanged"
        >
          <div v-if="s.loading" class="chat-placeholder" role="status">正在加载消息…</div>
          <div v-else-if="!visibleMessages.length && !s.runs.length" class="chat-welcome">
            <div class="welcome-symbol"><WorkspaceIcon name="sparkles" :size="30" /></div>
            <span class="welcome-eyebrow">你的 AI 协作空间</span>
            <h1>今天，想完成什么？</h1>
            <p>整理信息、分析问题、推进任务，让想法有条理地向前。</p>
            <div class="welcome-suggestions">
              <button
                v-for="suggestion in suggestions"
                :key="suggestion.title"
                type="button"
                class="suggestion-card"
                :disabled="s.sending || Boolean(s.pendingIntent)"
                @click="useSuggestion(suggestion.prompt)"
              >
                <span class="suggestion-icon"
                  ><WorkspaceIcon :name="suggestion.icon" :size="19" /></span
                ><strong>{{ suggestion.title }}</strong
                ><span>{{ suggestion.description }}</span
                ><WorkspaceIcon class="suggestion-arrow" name="right" :size="13" />
              </button>
            </div>
            <div v-if="!s.projects.length && !s.projectsLoading" class="project-onboarding">
              <WorkspaceIcon name="folder" :size="15" /><span
                >创建项目，为对话和文件留一个专属空间</span
              ><ElButton link type="primary" @click="emit('create-project')"
                >创建项目<WorkspaceIcon name="right" :size="12"
              /></ElButton>
            </div>
          </div>
          <article
            v-for="message in visibleMessages"
            :key="message.id"
            class="agent-message"
            :class="message.role"
          >
            <div class="message-role">
              <span class="message-author"
                ><span class="message-avatar" :class="message.role"
                  ><WorkspaceIcon
                    :name="message.role === 'user' ? 'user' : 'sparkles'"
                    :size="13" /></span
                >{{
                  message.role === "user" ? "你" : message.role === "assistant" ? "智能体" : "工具"
                }}</span
              ><span v-if="message.created_at">{{
                new Date(message.created_at).toLocaleTimeString("zh-CN", {
                  hour: "2-digit",
                  minute: "2-digit",
                })
              }}</span>
            </div>
            <details v-if="message.role === 'tool'">
              <summary>工具返回结果</summary>
              <pre>{{ messageText(message.content) }}</pre>
            </details>
            <MarkdownPreview v-else :content="messageText(message.content)" />
            <details v-for="tool in message.tool_calls || []" :key="tool.id" class="tool-call">
              <summary>
                {{ tool.name }} · {{ tool.error ? "失败" : tool.status || "已完成" }}
              </summary>
              <pre>{{ pretty(tool.args) }}</pre>
              <pre>{{ tool.error || tool.output }}</pre>
            </details>
            <div class="message-actions">
              <ElButton text size="small" @click="copy(messageText(message.content))">复制</ElButton
              ><ElButton
                v-if="message.role === 'user'"
                text
                size="small"
                :disabled="s.sending || s.pendingIntent"
                @click="workspace.savePrompt(messageText(message.content))"
                >再次编辑</ElButton
              >
            </div>
          </article>
          <article
            v-for="message in liveMessages"
            :key="message.id"
            class="agent-message assistant streaming"
          >
            <div class="message-role">智能体 · 生成中</div>
            <MarkdownPreview :content="message.content" />
          </article>
          <details v-if="activities.length" class="activity-inline">
            <summary>执行过程 · {{ activities.length }} 个事件</summary>
            <div v-for="(entry, index) in activities" :key="index">
              <details>
                <summary>
                  {{
                    entry.data?.name || entry.data?.tool_name || entry.data?.event || entry.method
                  }}
                </summary>
                <pre>{{ pretty(entry.data) }}</pre>
              </details>
            </div>
          </details>
          <ElAlert
            v-for="run in s.runs.filter((r) => r.status === 'failed')"
            :key="run.id"
            type="error"
            :closable="false"
            :title="run.error_message || '运行失败，请重新编辑消息后提交'"
          />
          <div v-if="activeRuns.length" class="run-queue" aria-label="运行和排队请求">
            <div v-for="run in activeRuns" :key="run.id" class="run-row">
              <span class="status-dot running" /><span>{{ statusLabel(run.status) }}</span
              ><span class="run-id">{{ run.id.slice(0, 8) }}</span
              ><ElButton link type="danger" @click="workspace.cancelRun(run.id)">{{
                run.status === "pending" ? "取消排队" : "停止"
              }}</ElButton>
            </div>
          </div>
          <section
            v-for="run in approvalRuns"
            :key="run.id"
            class="approval-panel"
            aria-label="工具调用审批"
          >
            <h3>需要你确认工具操作</h3>
            <div
              v-for="(action, index) in run.interrupts?.[0]?.action_requests || []"
              :key="index"
              class="approval-item"
            >
              <strong>{{ action.name }}</strong>
              <pre>{{ pretty(action.args) }}</pre>
              <ElRadioGroup v-model="decisions[`${run.id}:${index}`]"
                ><ElRadioButton value="approve">允许</ElRadioButton
                ><ElRadioButton value="reject">拒绝</ElRadioButton></ElRadioGroup
              >
            </div>
            <div class="approval-actions">
              <ElButton :loading="s.sending" @click="review(run, 'reject')">全部拒绝</ElButton
              ><ElButton type="primary" :loading="s.sending" @click="review(run)"
                >提交审批</ElButton
              >
            </div>
          </section>
          <ElAlert v-if="s.error" :title="s.error" type="error" :closable="false"
            ><ElButton v-if="s.pendingIntent" link @click="workspace.send(true)"
              >重试上次提交</ElButton
            ><ElButton v-else-if="s.threadId" link @click="workspace.loadHistory()"
              >重新加载</ElButton
            ></ElAlert
          >
          <ElAlert v-if="s.streamError" :title="s.streamError" type="warning" :closable="false" />
        </div>
        <button
          v-if="visibleMessages.length && !stickToBottom"
          class="jump-bottom"
          type="button"
          @click="
            stickToBottom = true;
            scrollToBottom();
          "
        >
          ↓ 回到最新消息
        </button>
        <footer ref="composerDock" class="agent-input-dock">
          <div class="chat-context-selectors">
            <div class="context-field">
              <label for="workspace-agent">智能体</label
              ><ElSelect
                id="workspace-agent"
                v-model="s.agentId"
                aria-label="选择智能体"
                placeholder="选择智能体"
                :disabled="locked"
                ><ElOption
                  v-for="agent in s.agents"
                  :key="agent.slug || agent.id"
                  :value="agent.slug || agent.id"
                  :label="agent.name"
              /></ElSelect>
            </div>
            <div class="context-field">
              <label for="workspace-project">项目</label>
              <div class="project-context-value">
                <ElSelect
                  id="workspace-project"
                  v-model="s.projectId"
                  aria-label="选择项目"
                  placeholder="选择一个项目"
                  :disabled="locked"
                  ><ElOption
                    v-for="project in s.projects"
                    :key="project.id"
                    :value="project.id"
                    :label="project.name" /></ElSelect
                ><button
                  v-if="!locked"
                  type="button"
                  class="context-create-project"
                  title="新建项目"
                  aria-label="新建项目"
                  @click="emit('create-project')"
                >
                  <WorkspaceIcon name="plus" :size="15" />
                </button>
              </div>
            </div>
            <div class="context-field">
              <label>模型</label
              ><ModelSelector
                v-model="s.modelSpec"
                placeholder="使用默认模型"
                :disabled="s.sending || Boolean(s.pendingIntent)"
                aria-label="选择模型"
              />
            </div>
          </div>
          <div class="message-composer">
            <div v-if="s.attachments.length" class="composer-attachments">
              <ElTag
                v-for="(attachment, index) in s.attachments"
                :key="attachment.path"
                :closable="!s.sending && !s.pendingIntent"
                @close="s.attachments.splice(index, 1)"
                >{{ attachment.name }}</ElTag
              >
            </div>
            <ElInput
              ref="composerInput"
              aria-label="消息内容"
              :model-value="s.prompt"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 8 }"
              maxlength="32000"
              :disabled="s.sending || Boolean(s.pendingIntent)"
              placeholder="输入你的问题，或将文件拖入这里…"
              @update:model-value="workspace.savePrompt"
              @keydown="inputKey"
            />
            <div class="composer-toolbar">
              <div class="composer-tools">
                <input
                  ref="fileInput"
                  type="file"
                  multiple
                  class="file-input"
                  @change="
                    workspace.uploadFiles(Array.from($event.target.files));
                    $event.target.value = '';
                  "
                /><ElButton
                  text
                  :loading="s.uploading"
                  :disabled="s.sending || Boolean(s.pendingIntent)"
                  @click="fileInput.click()"
                  ><WorkspaceIcon name="attachment" :size="17" /><span>添加附件</span></ElButton
                ><ElSelect
                  v-model="s.approvalMode"
                  aria-label="工具审批模式"
                  size="small"
                  :disabled="s.sending || Boolean(s.pendingIntent)"
                  ><ElOption value="default" label="敏感操作需审批" /><ElOption
                    value="always_trust"
                    label="本次请求信任工具"
                /></ElSelect>
              </div>
              <ElButton
                type="primary"
                :loading="s.sending"
                :disabled="
                  s.uploading ||
                  !s.prompt.trim() ||
                  !s.agentId ||
                  !s.projectId ||
                  Boolean(s.pendingIntent)
                "
                @click="workspace.send()"
                class="send-message-button"
                ><span>{{ activeRuns.length ? "加入队列" : "发送" }}</span
                ><WorkspaceIcon name="send" :size="16"
              /></ElButton>
            </div>
          </div>
          <div class="composer-hint">
            <span class="input-shortcuts"
              ><kbd>Enter</kbd> 发送<span class="shortcut-divider">·</span
              ><kbd>Shift + Enter</kbd> 换行</span
            ><span
              >{{ s.threadId ? "对话与文件已归入当前项目" : "对话会自动保存"
              }}<span class="hint-divider">·</span>AI 内容请核实</span
            >
          </div>
        </footer>
      </main>
      <aside
        v-if="panel"
        class="agent-detail-panel"
        :style="{ width: maximized ? '100%' : `${panelWidth}px` }"
      >
        <header>
          <strong>{{
            { state: "会话状态", files: "项目文件", activity: "执行过程" }[panel]
          }}</strong>
          <div>
            <ElButton text @click="maximized = !maximized">{{
              maximized ? "还原" : "最大化"
            }}</ElButton
            ><ElButton
              text
              @click="
                panel = '';
                maximized = false;
              "
              >关闭</ElButton
            >
          </div>
        </header>
        <div v-if="!maximized" class="panel-width-control">
          <span>面板宽度</span
          ><ElSlider
            v-model="panelWidth"
            :min="280"
            :max="700"
            :step="20"
            aria-label="面板宽度"
          /><span>{{ panelWidth }} px</span>
        </div>
        <div v-if="panel === 'state'" class="panel-scroll">
          <div class="state-overview">
            <span class="state-overview-icon"><WorkspaceIcon name="sparkles" :size="22" /></span
            ><strong>{{ selectedAgent?.name || "智能助手" }}</strong
            ><span>{{ lastRun ? statusLabel(lastRun.status) : "准备就绪" }}</span>
          </div>
          <dl class="state-facts">
            <div>
              <dt>所属项目</dt>
              <dd>{{ selectedProject?.name || "当前项目" }}</dd>
            </div>
            <div>
              <dt>使用模型</dt>
              <dd>{{ lastRun?.model_spec || s.modelSpec || "智能体默认模型" }}</dd>
            </div>
            <div>
              <dt>排队请求</dt>
              <dd>{{ s.runs.filter((r) => r.status === "pending").length }} 项</dd>
            </div>
            <div>
              <dt>会话编号</dt>
              <dd class="thread-identifier" :title="s.threadId">{{ s.threadId.slice(0, 12) }}</dd>
            </div>
          </dl>
          <section v-if="lastRun?.state?.todos?.length" class="state-tasks">
            <h4>任务进展</h4>
            <div
              v-for="(todo, index) in lastRun.state.todos"
              :key="index"
              :class="{ completed: todo.status === 'completed' }"
            >
              <WorkspaceIcon
                :name="todo.status === 'completed' ? 'check' : 'right'"
                :size="14"
              /><span>{{ todo.content || todo.title || todo.description || "任务" }}</span
              ><small v-if="todo.status === 'in_progress'">进行中</small>
            </div>
          </section>
          <details class="state-data">
            <summary>查看运行数据</summary>
            <pre>{{ pretty(lastRun?.state || {}) }}</pre>
          </details>
        </div>
        <div v-else-if="panel === 'activity'" class="panel-scroll">
          <div v-if="!s.activities.length" class="nav-state">暂无执行事件</div>
          <details v-for="(entry, index) in s.activities" :key="index">
            <summary>
              {{ entry.data?.name || entry.data?.event || entry.method
              }}<span v-if="entry.subagent_slug"> · {{ entry.subagent_slug }}</span>
            </summary>
            <pre>{{ pretty(entry) }}</pre>
          </details>
        </div>
        <div v-else class="panel-scroll" v-loading="fileLoading">
          <div class="file-toolbar">
            <ElButton text @click="loadFiles(filePath.split('/').slice(0, -1).join('/'))"
              >上一级</ElButton
            ><ElButton text @click="loadFiles(filePath)">刷新</ElButton
            ><span>{{ filePath || "/" }}</span>
          </div>
          <ElAlert v-if="fileError" :title="fileError" type="error" :closable="false" /><template
            v-if="!filePreview"
            ><button
              v-for="file in files"
              :key="file.path"
              type="button"
              class="file-row"
              @click="previewFile(file)"
            >
              <span>{{ file.is_dir ? "▸" : "▤" }} {{ file.name }}</span
              ><small>{{ file.is_dir ? "" : `${Math.ceil(file.size / 1024)} KB` }}</small>
            </button>
            <div v-if="!files.length && !fileError" class="nav-state">目录为空</div></template
          ><template v-else
            ><div class="file-toolbar">
              <ElButton link @click="filePreview = null">返回列表</ElButton
              ><ElButton link @click="downloadFile">下载</ElButton>
            </div>
            <strong>{{ filePreview.path }}</strong
            ><ElAlert
              v-if="filePreview.truncated"
              title="仅显示文件前2MB"
              type="warning"
              :closable="false"
            /><MarkdownPreview
              v-if="/\.md$/i.test(filePreview.path)"
              :content="filePreview.content"
            />
            <pre v-else>{{ filePreview.content }}</pre>
          </template>
        </div>
      </aside>
    </div>
  </section>
</template>
