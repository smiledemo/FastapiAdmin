<template>
  <div class="extension-detail" v-loading="loading">
    <div class="extension-toolbar">
      <ElButton @click="goBack">返回</ElButton>
      <h3>{{ currentSkill?.name || slug }}</h3>
      <template v-if="currentSkill && canManageCurrentSkill"
        ><ElButton @click="handleExport">导出 ZIP</ElButton
        ><ElButton v-if="!isBuiltinInstalledSkill" type="danger" plain @click="confirmDeleteSkill"
          >删除技能</ElButton
        ></template
      >
    </div>
    <ElEmpty v-if="!loading && !currentSkill" description="未找到技能" /><ElTabs
      v-if="currentSkill"
      v-model="activeTab"
      ><ElTabPane label="代码管理" name="editor"
        ><ElAlert
          v-if="isBuiltinInstalledSkill || isReadOnlySkill"
          :title="
            isBuiltinInstalledSkill ? '内置技能文件与依赖由代码维护，仅可查看' : '当前技能仅可查看'
          "
          type="info"
          :closable="false" />
        <div class="extension-actions">
          <ElButton @click="reloadTree">刷新目录</ElButton
          ><template v-if="canEditSkillFiles"
            ><ElButton @click="openCreateModal(false)">新建文件</ElButton
            ><ElButton @click="openCreateModal(true)">新建目录</ElButton></template
          >
        </div>
        <div class="extension-file-layout">
          <ElTree
            :data="treeData"
            node-key="key"
            :props="{ label: 'title' }"
            highlight-current
            :current-node-key="selectedPath"
            @node-click="(node) => handleTreeSelect([node.key], { node })"
          />
          <div>
            <div class="extension-toolbar">
              <strong>{{ selectedPath || "请选择文件" }}</strong
              ><ElButton
                v-if="selectedPath && !selectedIsDir && canEditSkillFiles"
                type="primary"
                :loading="savingFile"
                @click="saveCurrentFile()"
                >保存文件</ElButton
              >
            </div>
            <ElInput
              v-if="selectedPath && !selectedIsDir"
              v-model="fileContent"
              type="textarea"
              :rows="24"
              :readonly="!canEditSkillFiles"
              class="extension-code"
            /><ElEmpty v-else description="请选择文件" />
          </div></div></ElTabPane
      ><ElTabPane label="配置" name="config"
        ><ElForm label-position="top"
          ><ElFormItem label="启用状态"
            ><ElSwitch v-model="enabledForm" :disabled="!canManageCurrentSkill" /></ElFormItem
          ><ShareConfigForm
            ref="shareConfigFormRef"
            v-model="shareConfigForm"
            :auto-select-user-dept="true"
            :allowed-access-levels="allowedSkillAccessLevels"
            :disabled="!canManageCurrentSkill || isBuiltinInstalledSkill"
          /><ElButton
            v-if="canManageCurrentSkill"
            type="primary"
            :loading="savingShareConfig"
            @click="saveShareConfig"
            >保存设置</ElButton
          ><ElDivider /><ElFormItem
            v-for="group in dependencyGroups"
            :key="group.key"
            :label="group.title"
            ><p>{{ group.description }}</p>
            <ElSelect
              v-model="dependencyForm[group.formKey]"
              multiple
              filterable
              :disabled="!canEditSkillDependencies"
              :placeholder="group.emptyText"
              ><ElOption
                v-for="option in group.options"
                :key="option.value"
                :label="option.label"
                :value="option.value" /></ElSelect></ElFormItem
          ><ElButton
            v-if="canEditSkillDependencies"
            type="primary"
            :loading="savingDependencies"
            @click="saveDependencies"
            >保存依赖</ElButton
          ></ElForm
        ></ElTabPane
      ></ElTabs
    ><ElDialog
      v-model="createModalVisible"
      :title="createForm.isDir ? '新建目录' : '新建文件'"
      width="min(600px,94vw)"
      ><ElForm label-position="top"
        ><ElFormItem label="相对路径" required><ElInput v-model="createForm.path" /></ElFormItem
        ><ElFormItem v-if="!createForm.isDir" label="内容"
          ><ElInput v-model="createForm.content" type="textarea" :rows="10" /></ElFormItem></ElForm
      ><template #footer
        ><ElButton @click="createModalVisible = false">取消</ElButton
        ><ElButton type="primary" :loading="creatingNode" @click="handleCreateNode"
          >创建</ElButton
        ></template
      ></ElDialog
    >
  </div>
</template>
<script setup>
import "../extensions.scss";
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { message, Modal } from "./support";

import { skillApi } from "@/api/module_ai/extensions/skill_api";
import ShareConfigForm from "./ShareConfigForm.vue";

const route = useRoute();
const router = useRouter();
const slug = computed(() => decodeURIComponent(route.params.slug));

const loading = ref(false);
const currentSkill = ref(null);
const treeData = ref([]);
const selectedTreeKeys = ref([]);
const expandedKeys = ref([]);
const selectedPath = ref("");
const selectedIsDir = ref(false);
const fileContent = ref("");
const savingFile = ref(false);
const creatingNode = ref(false);
const savingDependencies = ref(false);
const savingShareConfig = ref(false);
const activeTab = ref("editor");

const skills = ref([]);
const createModalVisible = ref(false);
const createForm = reactive({ path: "", isDir: false, content: "" });
const allowedSkillAccessLevels = ref(["user"]);
const enabledForm = ref(true);
const shareConfigFormRef = ref(null);
const shareConfigForm = ref({
  version: 2,
  read_scope: { access_level: "user", department_ids: [], user_uids: [] },
  manage_scope: null,
});
const dependencyOptions = reactive({ tools: [], mcps: [], skills: [] });
const dependencyForm = reactive({
  tool_dependencies: [],
  mcp_dependencies: [],
  skill_dependencies: [],
});

const isInstalledSkill = computed(() => !!currentSkill.value?.dir_path);

const isBuiltinInstalledSkill = computed(() => {
  return !!(isInstalledSkill.value && currentSkill.value?.source_type === "builtin");
});
const canManageCurrentSkill = computed(() => currentSkill.value?.can_manage !== false);
const isReadOnlySkill = computed(() => isInstalledSkill.value && !canManageCurrentSkill.value);
const canEditSkillFiles = computed(
  () => canManageCurrentSkill.value && !isBuiltinInstalledSkill.value
);
const canEditSkillDependencies = computed(
  () => canManageCurrentSkill.value && !isBuiltinInstalledSkill.value
);

const toolDependencyOptions = computed(() =>
  (dependencyOptions.tools || []).map((i) =>
    typeof i === "object"
      ? { label: i.name || i.slug, value: i.slug || i.id }
      : { label: i, value: i }
  )
);
const mcpDependencyOptions = computed(() =>
  (dependencyOptions.mcps || []).map((i) => ({ label: i, value: i }))
);
const skillDependencyOptions = computed(() =>
  (dependencyOptions.skills || [])
    .filter((s) => s !== currentSkill.value?.slug)
    .map((i) => ({ label: i, value: i }))
);

const dependencyGroups = computed(() => [
  {
    key: "tools",
    formKey: "tool_dependencies",
    title: "工具依赖",
    shortTitle: "工具",
    description: "声明此 Skill 运行时需要调用的工具能力。",
    dropdownHint: "选择后 Agent 运行时会同时加载这些工具。",
    emptyText: "未声明工具依赖",
    options: toolDependencyOptions.value,
  },
  {
    key: "mcps",
    formKey: "mcp_dependencies",
    title: "MCP 依赖",
    shortTitle: "MCP",
    description: "声明此 Skill 依赖的 MCP 服务。",
    dropdownHint: "选择此 Skill 运行时需要的 MCP 服务。",
    emptyText: "未声明 MCP 依赖",
    options: mcpDependencyOptions.value,
  },
  {
    key: "skills",
    formKey: "skill_dependencies",
    title: "Skill 依赖",
    shortTitle: "Skill",
    description: "声明需要一起加载的其他 Skill。",
    dropdownHint: "依赖 Skill 会随当前 Skill 一起进入运行时可读范围。",
    emptyText: "未声明 Skill 依赖",
    options: skillDependencyOptions.value,
  },
]);

const goBack = () => {
  router.push({ path: "/ai/extensions", query: { tab: "skills" } });
};

const cloneShareConfig = (config) => ({
  version: 2,
  read_scope:
    config?.version === 2
      ? config.read_scope
        ? {
            access_level: config.read_scope.access_level || "global",
            department_ids: [...(config.read_scope.department_ids || [])],
            user_uids: [...(config.read_scope.user_uids || [])],
          }
        : null
      : {
          access_level: config?.access_level || "user",
          department_ids: [...(config?.department_ids || [])],
          user_uids: [...(config?.user_uids || [])],
        },
  manage_scope:
    config?.version === 2 && config.manage_scope
      ? {
          access_level: config.manage_scope.access_level || "global",
          department_ids: [...(config.manage_scope.department_ids || [])],
          user_uids: [...(config.manage_scope.user_uids || [])],
        }
      : null,
});

const syncShareConfigFromSkill = (skillRecord) => {
  enabledForm.value = skillRecord?.enabled !== false;
  shareConfigForm.value = cloneShareConfig(skillRecord?.share_config);
};

const fetchSkillDetail = async () => {
  loading.value = true;
  try {
    const skillResult = await skillApi.listSkills();
    skills.value = skillResult?.data || [];
    allowedSkillAccessLevels.value = skillResult?.allowed_access_levels || ["user"];

    const found = skills.value.find((s) => s.slug === slug.value);
    if (found) {
      currentSkill.value = found;
      syncDependencyFormFromSkill(found);
      syncShareConfigFromSkill(found);
      await reloadTree();
      await loadSkillFile(found.slug);
    }
    await fetchDependencyOptions(currentSkill.value?.slug);
  } catch {
    message.error("加载失败");
  } finally {
    loading.value = false;
  }
};

const fetchDependencyOptions = async (currentSlug) => {
  try {
    const result = await skillApi.getSkillDependencyOptions(currentSlug);
    const data = result?.data || {};
    dependencyOptions.tools = data.tools || [];
    dependencyOptions.mcps = data.mcps || [];
    dependencyOptions.skills = data.skills || [];
  } catch {
    // ignore
  }
};

const syncDependencyFormFromSkill = (skillRecord) => {
  dependencyForm.tool_dependencies = [...(skillRecord?.tool_dependencies || [])];
  dependencyForm.mcp_dependencies = [...(skillRecord?.mcp_dependencies || [])];
  dependencyForm.skill_dependencies = [...(skillRecord?.skill_dependencies || [])];
};

const normalizeTree = (nodes) =>
  (nodes || []).map((node) => ({
    title: node.name,
    key: node.path,
    isLeaf: !node.is_dir,
    path: node.path,
    is_dir: node.is_dir,
    children: node.is_dir ? normalizeTree(node.children || []) : undefined,
  }));

const resetFileState = () => {
  selectedPath.value = "";
  selectedIsDir.value = false;
  selectedTreeKeys.value = [];
  expandedKeys.value = [];
  fileContent.value = "";
};

const reloadTree = async () => {
  if (!currentSkill.value || !isInstalledSkill.value) return;
  loading.value = true;
  try {
    const result = await skillApi.getSkillTree(currentSkill.value.slug);
    const normalized = normalizeTree(result?.data || []);
    treeData.value = normalized;
    expandedKeys.value = [];
  } catch {
    message.error("加载目录树失败");
  } finally {
    loading.value = false;
  }
};

const loadSkillFile = async (skillSlug, path = "SKILL.md") => {
  try {
    const fileResult = await skillApi.getSkillFile(skillSlug, path);
    const content = fileResult?.data?.content || "";
    fileContent.value = content;
    selectedPath.value = path;
    selectedIsDir.value = false;
    selectedTreeKeys.value = [path];
  } catch {
    // file not found is ok
  }
};

const handleTreeSelect = async (keys, info) => {
  if (!keys?.length) {
    resetFileState();
    return;
  }
  const node = info?.node || {};
  const path = node.path || node.key;
  const isDir = !!node.is_dir;
  selectedTreeKeys.value = [path];
  selectedPath.value = path;
  selectedIsDir.value = isDir;
  if (isDir) {
    fileContent.value = "";
    return;
  }
  try {
    const result = await skillApi.getSkillFile(currentSkill.value.slug, path);
    const content = result?.data?.content || "";
    fileContent.value = content;
  } catch {
    message.error("文件读取失败");
  }
};

const saveCurrentFile = async (content = fileContent.value) => {
  if (!currentSkill.value || !selectedPath.value || selectedIsDir.value || !canEditSkillFiles.value)
    return;
  savingFile.value = true;
  try {
    await skillApi.updateSkillFile(currentSkill.value.slug, {
      path: selectedPath.value,
      content,
    });
    fileContent.value = content;
    message.success("已保存");
    if (selectedPath.value === "SKILL.md") await fetchSkillDetail();
  } catch {
    message.error("保存失败");
  } finally {
    savingFile.value = false;
  }
};

const confirmDeleteSkill = () => {
  const target = currentSkill.value;
  if (!target || !canManageCurrentSkill.value || isBuiltinInstalledSkill.value) return;
  const actionText = "删除";
  Modal.confirm({
    title: `确认${actionText}技能「${target.slug}」？`,
    content: "删除后无法恢复，所有文件和配置将永久消失。",
    okText: `确认${actionText}`,
    okType: "danger",
    cancelText: "取消",
    onOk: async () => {
      try {
        await skillApi.deleteSkill(target.slug);
        message.success(`已${actionText}`);
        router.push({ path: "/ai/extensions", query: { tab: "skills" } });
      } catch {
        message.error(`${actionText}失败`);
      }
    },
  });
};

const handleExport = async () => {
  if (!currentSkill.value || !isInstalledSkill.value || !canManageCurrentSkill.value) return;
  try {
    const response = await skillApi.exportSkill(currentSkill.value.slug);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${currentSkill.value.slug}.zip`;
    link.click();
    URL.revokeObjectURL(url);
  } catch {
    message.error("导出失败");
  }
};

const openCreateModal = (isDir) => {
  if (!currentSkill.value || !canEditSkillFiles.value) return;
  createForm.path = "";
  createForm.content = "";
  createForm.isDir = isDir;
  createModalVisible.value = true;
};

const handleCreateNode = async () => {
  if (!currentSkill.value || !createForm.path.trim() || !canEditSkillFiles.value) return;
  creatingNode.value = true;
  try {
    await skillApi.createSkillFile(currentSkill.value.slug, {
      path: createForm.path.trim(),
      is_dir: createForm.isDir,
      content: createForm.content,
    });
    createModalVisible.value = false;
    await reloadTree();
    message.success("创建成功");
  } catch {
    message.error("创建失败");
  } finally {
    creatingNode.value = false;
  }
};

const saveShareConfig = async () => {
  if (!currentSkill.value || !isInstalledSkill.value || !canManageCurrentSkill.value) return;
  if (!isBuiltinInstalledSkill.value) {
    const validation = shareConfigFormRef.value?.validate?.();
    if (validation && !validation.valid) {
      message.warning(validation.message || "请完善 Skill 生效范围");
      return;
    }
  }

  savingShareConfig.value = true;
  try {
    if (!isBuiltinInstalledSkill.value) {
      await skillApi.updateSkillShareConfig(currentSkill.value.slug, shareConfigForm.value);
    }
    const result = await skillApi.updateSkillEnabled(currentSkill.value.slug, enabledForm.value);
    if (result?.data) {
      currentSkill.value = result.data;
      syncShareConfigFromSkill(result.data);
    }
    message.success("设置已保存");
  } catch (error) {
    message.error(error?.response?.data?.detail || error.message || "保存设置失败");
  } finally {
    savingShareConfig.value = false;
  }
};

const saveDependencies = async () => {
  if (!currentSkill.value || !isInstalledSkill.value || !canEditSkillDependencies.value) return;
  savingDependencies.value = true;
  try {
    const result = await skillApi.updateSkillDependencies(currentSkill.value.slug, {
      tool_dependencies: dependencyForm.tool_dependencies,
      mcp_dependencies: dependencyForm.mcp_dependencies,
      skill_dependencies: dependencyForm.skill_dependencies,
    });
    const updated = result?.data;
    if (updated) {
      currentSkill.value = updated;
      syncDependencyFormFromSkill(updated);
    }
    message.success("依赖已更新");
  } catch {
    message.error("更新失败");
  } finally {
    savingDependencies.value = false;
  }
};

onMounted(() => {
  fetchSkillDetail();
});
</script>
