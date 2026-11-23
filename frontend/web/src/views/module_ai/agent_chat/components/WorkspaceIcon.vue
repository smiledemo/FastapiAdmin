<script setup>
import {
  ArrowDown,
  ArrowRight,
  ChatDotRound,
  Check,
  Close,
  Document,
  Expand,
  Files,
  Fold,
  FolderAdd,
  FolderOpened,
  FullScreen,
  Lock,
  MagicStick,
  MoreFilled,
  Operation,
  Paperclip,
  Plus,
  Search,
  Top,
  User,
} from "@element-plus/icons-vue";
defineProps({ name: { type: String, default: "chat" }, size: { type: Number, default: 18 } });
const icons = {
  down: ArrowDown,
  right: ArrowRight,
  chat: ChatDotRound,
  check: Check,
  close: Close,
  expand: Expand,
  file: Document,
  files: Files,
  fold: Fold,
  folderAdd: FolderAdd,
  folder: FolderOpened,
  fullscreen: FullScreen,
  lock: Lock,
  sparkles: MagicStick,
  more: MoreFilled,
  settings: Operation,
  attachment: Paperclip,
  plus: Plus,
  search: Search,
  send: Top,
  user: User,
};
</script>
<template>
  <span
    class="workspace-icon"
    aria-hidden="true"
    :style="{ width: `${size}px`, height: `${size}px` }"
    ><component :is="icons[name] || icons.chat"
  /></span>
</template>
<style scoped>
.workspace-icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  vertical-align: middle;
}
.workspace-icon :deep(svg) {
  width: 100%;
  height: 100%;
  fill: currentColor;
}
</style>
