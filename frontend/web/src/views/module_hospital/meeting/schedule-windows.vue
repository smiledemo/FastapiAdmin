<template>
  <div class="windows">
    <div v-for="(row, index) in windows" :key="index" class="interval">
      <ElInput v-model="row.start" type="datetime-local" aria-label="时间窗开始" />
      <ElInput v-model="row.end" type="datetime-local" aria-label="时间窗结束" />
      <ElButton link type="danger" @click="windows.splice(index, 1)">移除时间窗</ElButton>
    </div>
    <ElButton
      link
      type="primary"
      :disabled="windows.length >= 20"
      @click="windows.push({ start: '', end: '' })"
      >添加时间窗</ElButton
    >
  </div>
</template>

<script setup lang="ts">
import type { Window } from "./schedule-types";
const windows = defineModel<Window[]>({ required: true });
</script>

<style scoped>
.windows {
  display: grid;
  gap: 0.45rem;
}
.windows > .el-button {
  justify-self: start;
}
.interval {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}
.interval :deep(.el-input) {
  width: min(100%, 13rem);
}
</style>
