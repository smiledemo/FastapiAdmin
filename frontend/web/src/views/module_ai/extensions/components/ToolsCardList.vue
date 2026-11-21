<template>
  <div v-loading="loading">
    <div class="extension-toolbar">
      <ElInput
        v-model="searchQuery"
        placeholder="搜索工具名称、标识、描述或配置说明"
        clearable
      /><ElSelect v-model="selectedCategory" clearable placeholder="全部分类"
        ><ElOption label="全部分类" value="" /><ElOption
          v-for="cat in categories"
          :key="cat"
          :label="categoryLabels[cat] || cat"
          :value="cat" /></ElSelect
      ><ElButton @click="fetchTools">刷新</ElButton>
    </div>
    <ElEmpty
      v-if="!loading && !filteredTools.length"
      :description="searchQuery ? '无匹配工具' : '暂无工具'"
    />
    <div class="extension-grid">
      <ElCard
        v-for="tool in filteredTools"
        :key="getToolSlug(tool)"
        shadow="hover"
        class="extension-card"
        @click="selectTool(tool)"
        ><h3>{{ formatExtensionCardTitle(tool.name) }}</h3>
        <small>{{ getToolSlug(tool) }}</small>
        <p>{{ tool.description || "无描述" }}</p>
        <ElTag>{{ categoryLabels[tool.category] || tool.category }}</ElTag
        ><ElTag v-for="tag in (tool.tags || []).slice(0, 2)" :key="tag" type="info">{{
          tag
        }}</ElTag></ElCard
      >
    </div>
    <ElDialog
      v-model="detailVisible"
      :title="currentTool?.name || '工具详情'"
      width="min(720px, 94vw)"
      ><div v-if="currentTool" class="extension-dialog-body">
        <p class="preserve-text">{{ currentTool.description || "无描述" }}</p>
        <template v-if="currentTool.config_guide"
          ><h4>配置说明</h4>
          <p class="preserve-text">{{ currentTool.config_guide }}</p></template
        >
        <h4>分类</h4>
        <ElTag>{{ categoryLabels[currentTool.category] || currentTool.category }}</ElTag>
        <h4>标签</h4>
        <ElTag v-for="tag in currentTool.tags" :key="tag">{{ tag }}</ElTag
        ><ElTable v-if="currentTool.args?.length" :data="currentTool.args"
          ><ElTableColumn prop="name" label="参数名" /><ElTableColumn
            prop="type"
            label="类型" /><ElTableColumn prop="description" label="描述"
        /></ElTable></div
    ></ElDialog>
  </div>
</template>
<script setup>
import { computed, onMounted, ref } from "vue";
import { message } from "./support";

import { toolApi } from "@/api/module_ai/extensions/tool_api";

import { formatExtensionCardTitle } from "./support";

const loading = ref(false);
const searchQuery = ref("");
const selectedCategory = ref("");
const tools = ref([]);
const currentTool = ref(null);
const detailVisible = ref(false);

const categories = ["buildin", "knowledge", "mysql", "debug"];
const categoryLabels = { buildin: "内置工具", knowledge: "知识库", mysql: "MySQL", debug: "调试" };

const getToolSlug = (tool) => tool?.slug || tool?.id || "";

const filteredTools = computed(() => {
  let result = tools.value;
  if (selectedCategory.value) {
    result = result.filter((t) => t.category === selectedCategory.value);
  }
  if (searchQuery.value) {
    const q = searchQuery.value.toLowerCase();
    result = result.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        getToolSlug(t).toLowerCase().includes(q) ||
        t.description?.toLowerCase().includes(q) ||
        t.config_guide?.toLowerCase().includes(q)
    );
  }
  return result;
});

const selectTool = (tool) => {
  currentTool.value = tool;
  detailVisible.value = true;
};

const fetchTools = async () => {
  loading.value = true;
  try {
    const result = await toolApi.getTools();
    tools.value = result?.data || [];
  } catch {
    message.error("加载工具失败");
  } finally {
    loading.value = false;
  }
};

onMounted(fetchTools);

defineExpose({ fetchTools, loading });
</script>
