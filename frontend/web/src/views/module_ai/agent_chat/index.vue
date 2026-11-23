<script setup>
import { onMounted, onBeforeUnmount, computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { useElementSize, useMediaQuery } from "@vueuse/core";
import WorkspaceIcon from "./components/WorkspaceIcon.vue";
import ConversationNavSection from "./components/ConversationNavSection.vue";
import AgentChatComponent from "./components/AgentChatComponent.vue";
import { useAgentChatWorkspace } from "./useAgentChatWorkspace";
import "./workspace.scss";

defineOptions({ name: "AgentChatWorkspace" });
const route = useRoute(),
  router = useRouter();
const workspaceRoot = ref(null);
const viewportCompact = useMediaQuery("(max-width: 760px)");
const { width: workspaceWidth } = useElementSize(workspaceRoot);
const compact = computed(
  () => viewportCompact.value || (workspaceWidth.value > 0 && workspaceWidth.value <= 700)
);
const collapsed = ref(compact.value),
  createProjectOpen = ref(false),
  creatingProject = ref(false);
const projectName = ref(""),
  projectMode = ref("managed"),
  projectPath = ref("");
const workspace = useAgentChatWorkspace({
  onThreadChange: (threadId) => {
    const query = { ...route.query };
    if (threadId) query.thread_id = threadId;
    else delete query.thread_id;
    void router.replace({ query });
  },
});
const s = workspace.state;
watch(compact, (value) => {
  collapsed.value = value;
});
async function selectConversation(id) {
  await workspace.selectThread(id);
  if (compact.value && s.threadId === id) collapsed.value = true;
}
function newConversation(projectId = "") {
  workspace.newConversation(projectId);
  if (compact.value) collapsed.value = true;
}
let searchTimer;
watch(
  () => s.search,
  () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => workspace.refreshThreads(), 300);
  }
);
watch(
  () => route.query.thread_id,
  (id) => {
    if (id && id !== s.threadId) void workspace.selectThread(String(id));
    else if (!id && s.threadId) workspace.newConversation(s.projectId);
  }
);
async function createProject() {
  if (creatingProject.value) return;
  if (!projectName.value.trim()) {
    ElMessage.warning("请输入项目名称");
    return;
  }
  if (projectMode.value === "linked" && !projectPath.value.trim()) {
    ElMessage.warning("请输入工作空间内的相对目录");
    return;
  }
  creatingProject.value = true;
  try {
    await workspace.createProject(
      projectName.value.trim(),
      projectMode.value,
      projectMode.value === "linked" ? projectPath.value.trim() : null
    );
    createProjectOpen.value = false;
    projectName.value = "";
    projectPath.value = "";
  } catch (e) {
    ElMessage.error(e.message || "创建项目失败");
  } finally {
    creatingProject.value = false;
  }
}
onBeforeUnmount(() => clearTimeout(searchTimer));
onMounted(() =>
  workspace.initialize({
    threadId: String(route.query.thread_id || ""),
    agentId: String(route.query.agent_id || ""),
    projectId: String(route.query.project_id || ""),
  })
);
</script>
<template>
  <div
    ref="workspaceRoot"
    class="fa-full-height agent-chat-workspace"
    :class="{ 'nav-collapsed': collapsed, 'compact-workspace': compact }"
  >
    <button
      v-if="compact && !collapsed"
      class="conversation-nav-backdrop"
      type="button"
      aria-label="关闭会话导航"
      @click="collapsed = true"
    />
    <aside class="conversation-sidebar" aria-label="项目与会话导航">
      <div class="nav-brand">
        <span class="workspace-brand-mark"><WorkspaceIcon name="sparkles" :size="21" /></span>
        <div v-if="!collapsed" class="workspace-brand-copy">
          <strong>对话工作台</strong><span>让每一次对话，都有进展</span>
        </div>
        <button
          class="nav-collapse-button"
          type="button"
          :aria-label="collapsed ? '展开导航' : '收起导航'"
          :title="collapsed ? '展开导航' : '收起导航'"
          @click="collapsed = !collapsed"
        >
          <WorkspaceIcon :name="collapsed ? 'expand' : 'fold'" :size="17" />
        </button>
      </div>
      <div class="nav-create">
        <ElButton
          class="new-conversation-button"
          type="primary"
          :title="collapsed ? '新建对话' : undefined"
          :disabled="s.sending || s.uploading || Boolean(s.pendingIntent)"
          @click="newConversation()"
          ><WorkspaceIcon name="plus" :size="18" /><span v-if="!collapsed">新建对话</span></ElButton
        >
        <button
          v-if="!collapsed"
          class="new-project-button"
          type="button"
          :disabled="s.sending || s.uploading"
          @click="createProjectOpen = true"
        >
          <WorkspaceIcon name="folderAdd" :size="17" /><span>新建项目</span
          ><WorkspaceIcon name="plus" :size="14" />
        </button>
      </div>
      <ElInput
        v-if="!collapsed"
        v-model="s.search"
        placeholder="搜索对话"
        clearable
        class="conversation-search"
        aria-label="搜索对话"
        ><template #prefix><WorkspaceIcon name="search" :size="15" /></template
      ></ElInput>
      <ConversationNavSection
        :collapsed="collapsed"
        :current-chat-id="s.threadId"
        :chats-list="s.threads"
        :projects="s.projects"
        :projects-loading="s.projectsLoading"
        :projects-error="s.projectsError"
        :project-pending-id="s.projectPendingId"
        :has-more-chats="s.hasMore"
        :is-loading-more="s.loadingMore"
        @select-chat="selectConversation"
        @create-project-chat="newConversation"
        @rename-project="workspace.renameProject"
        @delete-project="workspace.deleteProject"
        @rename-chat="workspace.renameThread"
        @delete-chat="workspace.deleteThread"
        @toggle-pin="workspace.togglePin"
        @load-more-chats="workspace.refreshThreads(true)"
        @retry-projects="workspace.refreshProjects"
      />
      <div v-if="!collapsed" class="nav-footnote">
        <WorkspaceIcon name="lock" :size="13" /><span>个人工作空间</span
        ><span class="project-count">{{ s.projects.length }} 个项目</span>
      </div>
    </aside>
    <AgentChatComponent :workspace="workspace" @create-project="createProjectOpen = true">
      <template #header-left
        ><button
          v-if="collapsed"
          type="button"
          class="header-nav-toggle"
          aria-label="展开会话导航"
          @click="collapsed = false"
        >
          <WorkspaceIcon name="expand" :size="18" /></button
      ></template>
      <template #header-right><slot name="header-right" /></template>
    </AgentChatComponent>
    <ElDialog
      v-model="createProjectOpen"
      title="新建项目"
      width="min(460px, calc(100vw - 32px))"
      :close-on-click-modal="!creatingProject"
      :close-on-press-escape="!creatingProject"
      ><ElForm label-position="top" @submit.prevent="createProject"
        ><ElFormItem label="项目名称"
          ><ElInput v-model="projectName" maxlength="255" :disabled="creatingProject" /></ElFormItem
        ><ElFormItem label="工作目录"
          ><ElRadioGroup v-model="projectMode" :disabled="creatingProject"
            ><ElRadioButton value="managed">自动创建目录</ElRadioButton
            ><ElRadioButton value="linked">关联已有目录</ElRadioButton></ElRadioGroup
          ></ElFormItem
        ><ElFormItem v-if="projectMode === 'linked'" label="当前用户工作空间内的相对路径"
          ><ElInput
            v-model="projectPath"
            placeholder="例如 projects/my-project"
            :disabled="creatingProject"
        /></ElFormItem>
        <p>删除项目和对话时，工作目录中的文件会保留。</p></ElForm
      ><template #footer
        ><ElButton :disabled="creatingProject" @click="createProjectOpen = false">取消</ElButton
        ><ElButton type="primary" :loading="creatingProject" @click="createProject"
          >创建</ElButton
        ></template
      ></ElDialog
    >
  </div>
</template>
