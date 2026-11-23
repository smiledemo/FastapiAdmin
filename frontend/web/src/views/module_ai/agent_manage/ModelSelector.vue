<script setup>
import { onMounted, ref } from "vue";
import { agentApi } from "./api";
import { ElMessage } from "element-plus";
defineProps({
  modelValue: { type: String, default: "" },
  placeholder: { type: String, default: "使用智能体默认模型" },
});
const emit = defineEmits(["update:modelValue"]);
const models = ref([]);
onMounted(async () => {
  try {
    const result = await agentApi.models();
    models.value = result.models || [];
  } catch (e) {
    ElMessage.error(e.message || "加载模型失败");
  }
});
</script>
<template>
  <ElSelect
    :model-value="modelValue"
    filterable
    clearable
    :placeholder="placeholder"
    @update:model-value="emit('update:modelValue', $event || '')"
    ><ElOption v-for="m in models" :key="m.value" :value="m.value" :label="m.label"
  /></ElSelect>
</template>
