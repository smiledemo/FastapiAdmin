<template>
  <div v-if="offset || more">
    <ElButton :disabled="busy || !offset" @click="$emit('page', offset - 50)">上一页</ElButton>
    <span> 第 {{ offset / 50 + 1 }} 页 </span>
    <ElButton :disabled="busy || !more" @click="$emit('page', offset + 50)">下一页</ElButton>
  </div>
</template>
<script setup lang="ts">
defineProps<{ offset: number; more: boolean; busy: boolean }>();
defineEmits<{ page: [start: number] }>();
</script>
