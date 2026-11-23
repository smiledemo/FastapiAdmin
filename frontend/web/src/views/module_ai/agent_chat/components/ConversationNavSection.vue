<script setup>
// 迁移自 Yuxi ConversationNavSection，保留项目分组、状态汇总和分批展开逻辑。
import { computed, ref } from "vue";
import { ElMessageBox } from "element-plus";
import ConversationNavItem from "./ConversationNavItem.vue";
import WorkspaceIcon from "./WorkspaceIcon.vue";
import { buildProjectConversationGroups } from "../utils/projectConversationGroups";
const props = defineProps({
  currentChatId: String,
  chatsList: { type: Array, default: () => [] },
  projects: { type: Array, default: () => [] },
  projectsLoading: Boolean,
  projectsError: String,
  projectPendingId: String,
  hasMoreChats: Boolean,
  isLoadingMore: Boolean,
  collapsed: Boolean,
  showHistory: { type: Boolean, default: true },
});
const emit = defineEmits([
  "select-chat",
  "delete-chat",
  "rename-chat",
  "toggle-pin",
  "load-more-chats",
  "rename-project",
  "delete-project",
  "create-project-chat",
  "retry-projects",
]);
const projectsExpanded = ref(true),
  recentExpanded = ref(true),
  expandedProjects = ref(new Set()),
  visibleCounts = ref({});
const grouped = computed(() => buildProjectConversationGroups(props.projects, props.chatsList));
const groups = computed(() =>
  grouped.value.groups.map((group) => ({
    ...group,
    visibleConversations: group.conversations.slice(0, visibleCounts.value[group.project.id] ?? 5),
    hasMore: group.conversations.length > (visibleCounts.value[group.project.id] ?? 5),
  }))
);
function toggleProject(id) {
  const next = new Set(expandedProjects.value);
  next.has(id) ? next.delete(id) : next.add(id);
  expandedProjects.value = next;
}
async function projectAction(action, project) {
  try {
    if (action === "rename") {
      const { value } = await ElMessageBox.prompt("请输入项目名称", "重命名项目", {
        inputValue: project.name,
        inputValidator: (v) => Boolean(v?.trim()) || "名称不能为空",
      });
      emit("rename-project", { projectId: project.id, name: value.trim() });
    } else {
      await ElMessageBox.confirm(
        `删除项目“${project.name}”及其中的对话？文件夹和文件仍会保留。`,
        "删除项目",
        { type: "warning" }
      );
      emit("delete-project", project.id);
    }
  } catch {
    /* 用户取消。 */
  }
}
</script>
<template>
  <section v-if="showHistory && !collapsed" class="conversation-nav-section">
    <section v-if="projectsLoading || projectsError || groups.length" class="history-group">
      <button
        class="history-label"
        type="button"
        :aria-expanded="projectsExpanded"
        @click="projectsExpanded = !projectsExpanded"
      >
        <WorkspaceIcon :name="projectsExpanded ? 'down' : 'right'" :size="11" /><span>项目</span
        ><span class="group-count">{{ groups.length }}</span>
      </button>
      <div v-if="projectsExpanded">
        <div v-if="projectsLoading" class="nav-state">正在加载项目…</div>
        <div v-else-if="projectsError" class="nav-state" role="alert">
          项目加载失败 <ElButton link @click="emit('retry-projects')">重试</ElButton>
        </div>
        <section v-for="group in groups" v-else :key="group.project.id" class="project-group">
          <div class="project-row" :class="{ pending: projectPendingId === group.project.id }">
            <button
              class="project-select"
              type="button"
              :aria-expanded="expandedProjects.has(group.project.id)"
              @click="toggleProject(group.project.id)"
            >
              <WorkspaceIcon
                :name="expandedProjects.has(group.project.id) ? 'down' : 'right'"
                :size="11"
              /><WorkspaceIcon name="folder" :size="16" />
              <span class="conversation-label">{{ group.project.name }}</span>
            </button>
            <span
              v-if="group.threadStatus !== 'done'"
              class="status-dot"
              :class="{ running: group.threadStatus === 'loading' }"
              :aria-label="group.threadStatus === 'loading' ? '项目有对话正在运行' : '项目有新回复'"
            />
            <button
              class="nav-action"
              type="button"
              :aria-label="`在项目${group.project.name}中新建对话`"
              :disabled="projectPendingId === group.project.id"
              @click="emit('create-project-chat', group.project.id)"
            >
              <WorkspaceIcon name="plus" :size="15" />
            </button>
            <ElDropdown
              trigger="click"
              :disabled="projectPendingId === group.project.id"
              @command="projectAction($event, group.project)"
              ><button class="nav-action" type="button" aria-label="项目操作">
                <WorkspaceIcon name="more" :size="16" /></button
              ><template #dropdown
                ><ElDropdownMenu
                  ><ElDropdownItem command="rename">重命名项目</ElDropdownItem
                  ><ElDropdownItem command="delete" divided
                    >删除项目</ElDropdownItem
                  ></ElDropdownMenu
                ></template
              ></ElDropdown
            >
          </div>
          <div v-if="expandedProjects.has(group.project.id)">
            <ConversationNavItem
              v-for="chat in group.visibleConversations"
              :key="chat.id"
              :chat="chat"
              :current-chat-id="currentChatId"
              nested
              @select-chat="emit('select-chat', $event)"
              @delete-chat="emit('delete-chat', $event)"
              @rename-chat="emit('rename-chat', $event)"
              @toggle-pin="emit('toggle-pin', $event)"
            />
            <button
              v-if="group.hasMore"
              type="button"
              class="show-more"
              @click="visibleCounts[group.project.id] = (visibleCounts[group.project.id] ?? 5) + 10"
            >
              展开显示
            </button>
            <div v-if="!group.conversations.length" class="nav-state">暂无对话</div>
          </div>
        </section>
      </div>
    </section>
    <section class="history-group">
      <button
        class="history-label"
        type="button"
        :aria-expanded="recentExpanded"
        @click="recentExpanded = !recentExpanded"
      >
        <WorkspaceIcon :name="recentExpanded ? 'down' : 'right'" :size="11" /><span>最近对话</span
        ><span class="group-count">{{ grouped.otherConversations.length }}</span>
      </button>
      <div v-if="recentExpanded">
        <ConversationNavItem
          v-for="chat in grouped.otherConversations"
          :key="chat.id"
          :chat="chat"
          :current-chat-id="currentChatId"
          @select-chat="emit('select-chat', $event)"
          @delete-chat="emit('delete-chat', $event)"
          @rename-chat="emit('rename-chat', $event)"
          @toggle-pin="emit('toggle-pin', $event)"
        />
        <div v-if="!grouped.otherConversations.length && !projectsLoading" class="nav-state">
          <WorkspaceIcon name="chat" :size="24" /><span>还没有对话记录</span
          ><small>从一个问题开始，内容会自动保存在这里</small>
        </div>
      </div>
    </section>
    <ElButton
      v-if="hasMoreChats"
      class="load-more"
      link
      :loading="isLoadingMore"
      @click="emit('load-more-chats')"
      >加载更多</ElButton
    >
  </section>
</template>
