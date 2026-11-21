<script setup>
import { ref, onMounted } from "vue";
import { agentApi } from "./api";
import { ElMessage, ElMessageBox } from "element-plus";
defineProps({ modelValue: { type: String, default: "" } });
const emit = defineEmits(["update:modelValue"]);
const projects = ref([]),
  loading = ref(false);
async function load() {
  loading.value = true;
  try {
    projects.value = (await agentApi.projects()).projects || [];
  } catch (e) {
    ElMessage.error(e.message || "加载 Project 失败");
  } finally {
    loading.value = false;
  }
}
async function create() {
  try {
    const { value } = await ElMessageBox.prompt("输入 Project 名称", "新建 Project", {
      inputValidator: (v) => Boolean(v?.trim()) || "请输入名称",
    });
    const project = await agentApi.createProject({ name: value.trim() });
    await load();
    emit("update:modelValue", project.id);
  } catch (e) {
    if (e?.message) ElMessage.error(e.message);
  }
}
onMounted(load);
</script>
<template>
  <div class="manage-toolbar">
    <ElSelect
      :model-value="modelValue"
      :loading="loading"
      filterable
      placeholder="选择 Project"
      @update:model-value="emit('update:modelValue', $event)"
      ><ElOption v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" /></ElSelect
    ><ElButton @click="create">新建 Project</ElButton>
  </div>
</template>
