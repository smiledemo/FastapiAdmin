<template>
  <div>
    <div v-for="(_, i) in values" :key="i" class="line">
      <ValueInput v-model="values[i]!" :integer="integer" /><ElButton
        link
        @click="values.splice(i, 1)"
        >移除</ElButton
      >
    </div>
    <ElButton :disabled="values.length >= (limit ?? 200)" @click="values.push('')"
      >添加取值</ElButton
    >
  </div>
</template>
<script setup lang="ts">
import ValueInput from "./value-input.vue";
defineProps<{ integer?: boolean; limit?: number }>();
const values = defineModel<(string | number | boolean | null)[]>({ required: true });
</script>
<style scoped>
.line {
  display: flex;
  gap: 8px;
  margin: 4px 0;
}
</style>
