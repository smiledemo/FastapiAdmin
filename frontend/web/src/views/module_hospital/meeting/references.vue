<template>
  <ul v-if="items.length" class="references">
    <li v-for="item in items" :key="item.id">
      <template v-if="item.source">
        <ElButton link type="primary" @click="emit('open', item.source.version_id)">
          {{ item.source.title }} · 第 {{ item.source.version_no }} 版
        </ElButton>
        <span v-if="item.source.location?.page_label">
          · {{ item.source.location.page_label }}</span
        >
        <p v-if="item.reason">{{ item.reason }}</p>
      </template>
      <span v-else>来源当前不可访问</span>
    </li>
  </ul>
</template>

<script setup lang="ts">
import type { Attachment } from "./types";
defineProps<{ items: Attachment[] }>();
const emit = defineEmits<{ open: [number] }>();
</script>

<style scoped>
.references {
  margin: 0;
  padding-left: 1.25rem;
  overflow-wrap: anywhere;
}
p {
  margin: 0.25rem 0;
}
.references :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
}
</style>
