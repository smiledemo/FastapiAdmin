<script setup>
import { ElMessageBox } from "element-plus";
import WorkspaceIcon from "./WorkspaceIcon.vue";
const props = defineProps({ chat: Object, currentChatId: String, nested: Boolean });
const emit = defineEmits(["select-chat", "delete-chat", "rename-chat", "toggle-pin"]);
async function command(action) {
  try {
    if (action === "rename") {
      const { value } = await ElMessageBox.prompt("请输入对话标题", "重命名对话", {
        inputValue: props.chat.title,
        inputValidator: (v) => Boolean(v?.trim()) || "标题不能为空",
      });
      emit("rename-chat", { threadId: props.chat.id, title: value.trim() });
    } else if (action === "delete") {
      await ElMessageBox.confirm("删除此对话？项目文件仍会保留。", "删除对话", { type: "warning" });
      emit("delete-chat", props.chat.id);
    } else emit("toggle-pin", props.chat);
  } catch {
    /* 用户关闭输入或确认框。 */
  }
}
</script>
<template>
  <div class="conversation-nav-item" :class="{ active: chat.id === currentChatId, nested }">
    <button
      type="button"
      class="conversation-select"
      :title="chat.title"
      :aria-current="chat.id === currentChatId ? 'page' : undefined"
      @click="emit('select-chat', chat.id)"
    >
      <span
        v-if="chat.thread_status === 'loading'"
        class="status-dot running"
        aria-label="正在运行"
      />
      <span v-else-if="chat.thread_status === 'ready'" class="status-dot" aria-label="有新回复" />
      <WorkspaceIcon v-if="!nested" name="chat" :size="15" />
      <span v-if="chat.is_pinned" class="pin-indicator" aria-label="已置顶">•</span>
      <span class="conversation-label">{{ chat.title || "新的对话" }}</span>
    </button>
    <ElDropdown trigger="click" @command="command">
      <button type="button" class="nav-action conversation-more" aria-label="对话操作">
        <WorkspaceIcon name="more" :size="16" />
      </button>
      <template #dropdown
        ><ElDropdownMenu>
          <ElDropdownItem command="rename">重命名</ElDropdownItem>
          <ElDropdownItem command="pin">{{ chat.is_pinned ? "取消置顶" : "置顶" }}</ElDropdownItem>
          <ElDropdownItem command="delete" divided>删除对话</ElDropdownItem>
        </ElDropdownMenu></template
      >
    </ElDropdown>
  </div>
</template>
