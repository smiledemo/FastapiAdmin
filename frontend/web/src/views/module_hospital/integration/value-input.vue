<template>
  <div class="cell">
    <ElSelect aria-label="值类型" :model-value="type" @change="change" style="width: 104px">
      <ElOption label="文本" value="string" /><ElOption label="数字" value="number" /><ElOption
        label="布尔"
        value="boolean"
      /><ElOption v-if="nullable" label="空值" value="null" />
    </ElSelect>
    <ElInput
      v-if="type === 'string'"
      :model-value="String(model)"
      placeholder="按原文录入"
      @input="(v) => (model = v)"
    />
    <ElInputNumber
      v-if="type === 'number'"
      :model-value="Number(model)"
      :controls="false"
      :precision="integer ? 0 : undefined"
      :min="-Number.MAX_SAFE_INTEGER"
      :max="Number.MAX_SAFE_INTEGER"
      @update:model-value="(v) => (model = v ?? null)"
    />
    <ElSwitch
      v-if="type === 'boolean'"
      :model-value="model === true"
      active-text="是"
      inactive-text="否"
      @change="(v) => (model = !!v)"
    />
  </div>
</template>
<script setup lang="ts">
import { computed } from "vue";
defineProps<{ nullable?: boolean; integer?: boolean }>();
const model = defineModel<string | number | boolean | null>({ required: true });
const type = computed(() => (model.value == null ? "null" : typeof model.value));
function change(v: string) {
  model.value = v === "string" ? "" : v === "boolean" ? false : v === "number" ? 0 : null;
}
</script>
<style scoped>
.cell {
  display: flex;
  gap: 6px;
  align-items: center;
  flex-wrap: wrap;
}
.cell .el-input {
  flex: 1;
  min-width: 90px;
}
</style>
