<script setup>
import { onMounted, ref } from "vue";
import { request } from "@utils";
import { ElMessage } from "element-plus";
defineProps({ modelValue: { type: String, default: "" } });
const emit = defineEmits(["update:modelValue"]);
const models = ref([]);
onMounted(async () => {
  try {
    const result = await request({
      url: "/agents/agent/models",
      method: "get",
      showSuccessMessage: false,
    });
    models.value = result.data.models || [];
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
    placeholder="使用智能体默认模型"
    @update:model-value="emit('update:modelValue', $event || '')"
    ><ElOption v-for="m in models" :key="m.value" :value="m.value" :label="m.label"
  /></ElSelect>
</template>
