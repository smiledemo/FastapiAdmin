<template>
  <div v-if="canViewExtensions" class="fa-full-height extensions-page">
    <ElTabs v-model="activeTab"
      ><ElTabPane v-if="canViewSkills" label="技能" name="skills" /><ElTabPane
        v-if="canViewTools"
        label="工具"
        name="tools" /><ElTabPane v-if="canViewMcp" label="MCP" name="mcp"
    /></ElTabs>
    <div class="extensions-content">
      <SkillCardList v-if="canViewSkills && activeTab === 'skills'" /><ToolsCardList
        v-else-if="canViewTools && activeTab === 'tools'"
      /><McpCardList v-else-if="canViewMcp && activeTab === 'mcp'" />
    </div>
  </div>
</template>
<script setup>
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useAuth } from "@/hooks/core/useAuth";
import SkillCardList from "./components/SkillCardList.vue";
import ToolsCardList from "./components/ToolsCardList.vue";
import McpCardList from "./components/McpCardList.vue";
import "./extensions.scss";
const route = useRoute(),
  router = useRouter();
const { hasAuth } = useAuth({ menuOnly: true });
const canViewExtensions = computed(() => hasAuth("module_ai:extensions:query"));
const canViewSkills = computed(() => hasAuth("module_ai:skills:query"));
const canViewTools = computed(() => hasAuth("module_ai:tools:query"));
const canViewMcp = computed(() => hasAuth("module_ai:mcp:query"));
const activeTab = computed({
  get: () => {
    if (route.query.tab === "tools" && canViewTools.value) return "tools";
    if (route.query.tab === "mcp" && canViewMcp.value) return "mcp";
    if (canViewSkills.value) return "skills";
    if (canViewTools.value) return "tools";
    if (canViewMcp.value) return "mcp";
    return "";
  },
  set: (tab) => router.replace({ query: { ...route.query, tab } }),
});
</script>
