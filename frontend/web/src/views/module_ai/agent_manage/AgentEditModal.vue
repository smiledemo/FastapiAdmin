<script setup>
import { computed, nextTick, reactive, ref } from "vue";
import { message } from "../extensions/components/support";
import ShareConfigForm from "../extensions/components/ShareConfigForm.vue";
import RuntimeConfigForm from "./RuntimeConfigForm.vue";
import { isBuiltinAgent, useAgentStore } from "./store";
import { useUserStore } from "../extensions/components/support";
import { normalizeAgent } from "./agentConfigUtils";
const MAX_IMAGE_UPLOAD_SIZE_MB = 5,
  MAX_IMAGE_UPLOAD_SIZE_BYTES = 5 * 1024 * 1024;
import { request } from "@utils";
const userApi = {
  async uploadImage(file) {
    const data = new FormData();
    data.append("file", file);
    const result = await request({
      url: "/common/file/upload?upload_type=avatar",
      method: "post",
      data,
      headers: { "Content-Type": undefined },
    });
    return { image_url: result.data.file_url };
  },
};
defineProps({
  backendOptions: { type: Array, default: () => [] },
});

const emit = defineEmits(["saved"]);

const userStore = useUserStore();
const agentStore = useAgentStore();

const DEFAULT_AGENT_BACKEND_ID = "ChatbotAgent";
const SUB_AGENT_BACKEND_ID = "SubAgentBackend";
const runtimeAgentModalTabs = ["model", "tools", "other"];

const showAgentModal = ref(false);
const editingAgentId = ref(null);
const agentModalActiveTab = ref("basic");
const agentIconUploading = ref(false);
const saving = ref(false);
const agentShareConfigFormRef = ref(null);
const agentNameInputRef = ref(null);
const agentShareConfig = ref({
  version: 2,
  read_scope: { access_level: "user", department_ids: [], user_uids: [] },
  manage_scope: null,
});
const agentForm = reactive({
  slug: "",
  name: "",
  backend_id: DEFAULT_AGENT_BACKEND_ID,
  description: "",
  icon: "",
});

// 基本配置的原始基线，用于在标题栏显示「有修改」状态。slug / backend_id
// 仅在创建模式可编辑，因此新建时不参与比对。
const originalAgentForm = ref({ name: "", description: "", icon: "" });
const originalShareConfig = ref(null);

const snapshotAgentForm = () => ({
  name: (agentForm.name || "").trim(),
  description: (agentForm.description || "").trim(),
  icon: (agentForm.icon || "").trim(),
});

const cloneShareConfig = (share) => {
  if (!share) return null;
  const cloneScope = (scope) =>
    scope
      ? {
          access_level: scope.access_level,
          department_ids: [...(scope.department_ids || [])],
          user_uids: [...(scope.user_uids || [])],
        }
      : null;
  return {
    version: share.version,
    read_scope: cloneScope(share.read_scope),
    manage_scope: cloneScope(share.manage_scope),
  };
};

const snapshotShareConfig = () => {
  if (!editingAgentId.value) return null;
  if (isBuiltinAgent({ id: editingAgentId.value })) {
    return cloneShareConfig({
      version: 2,
      read_scope: { access_level: "global", department_ids: [], user_uids: [] },
      manage_scope: null,
    });
  }
  return cloneShareConfig(agentShareConfig.value);
};

const stringifyShareConfig = (share) => {
  if (!share) return "";
  const sortIds = (arr) => [...(arr || [])].map((v) => String(v)).sort();
  return JSON.stringify({
    version: share.version,
    read_scope: {
      access_level: share.read_scope?.access_level || null,
      department_ids: sortIds(share.read_scope?.department_ids),
      user_uids: sortIds(share.read_scope?.user_uids),
    },
    manage_scope: share.manage_scope
      ? {
          access_level: share.manage_scope.access_level,
          department_ids: sortIds(share.manage_scope.department_ids),
          user_uids: sortIds(share.manage_scope.user_uids),
        }
      : null,
  });
};

const hasProfileChanges = computed(() => {
  if (!editingAgentId.value) return false;
  const currentForm = snapshotAgentForm();
  const baselineForm = originalAgentForm.value;
  if (
    currentForm.name !== baselineForm.name ||
    currentForm.description !== baselineForm.description ||
    currentForm.icon !== baselineForm.icon
  ) {
    return true;
  }
  if (!canEditAgentShareConfig.value) return false;
  const currentShare = snapshotShareConfig();
  const baselineShare = originalShareConfig.value;
  if (!currentShare || !baselineShare) return false;
  return stringifyShareConfig(currentShare) !== stringifyShareConfig(baselineShare);
});

const captureProfileBaseline = () => {
  originalAgentForm.value = snapshotAgentForm();
  originalShareConfig.value = snapshotShareConfig();
};

const hasAnyUnsavedChanges = computed(() => agentStore.hasConfigChanges || hasProfileChanges.value);

const agentModalMenuItems = computed(() => {
  const items = [{ key: "basic", label: "基本信息" }];
  if (editingAgentId.value) {
    items.push(
      { key: "model", label: "模型配置" },
      { key: "tools", label: "工具配置" },
      { key: "other", label: "其他配置" }
    );
  }
  return items;
});

const runtimeConfigSegment = computed(() =>
  runtimeAgentModalTabs.includes(agentModalActiveTab.value) ? agentModalActiveTab.value : "model"
);
const isRuntimeAgentModalTab = (key) => runtimeAgentModalTabs.includes(key);
const getDefaultBackendId = () => DEFAULT_AGENT_BACKEND_ID;
const isSubAgentBackend = (backendId) => backendId === SUB_AGENT_BACKEND_ID;

const getInitialShareConfig = () => ({
  version: 2,
  read_scope: {
    access_level: "user",
    department_ids: [],
    user_uids: userStore.uid ? [userStore.uid] : [],
  },
  manage_scope: null,
});

const normalizeShareConfigForPayload = () => {
  if (isBuiltinAgent({ id: editingAgentId.value })) {
    return {
      version: 2,
      read_scope: { access_level: "global", department_ids: [], user_uids: [] },
      manage_scope: null,
    };
  }
  return agentShareConfig.value || getInitialShareConfig();
};

const isEditingBuiltinAgent = computed(() => isBuiltinAgent({ id: editingAgentId.value }));
const canEditAgentShareConfig = computed(() => !isEditingBuiltinAgent.value);
const getAgentShareAllowedLevels = () => {
  if (isEditingBuiltinAgent.value) return ["global"];
  if (userStore.isAdmin) return ["global", "department", "user"];
  return ["user"];
};

const agentModalTitle = computed(() => (editingAgentId.value ? "编辑智能体" : "新增智能体"));
const generateDefaultAgentProfile = () => {
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, "");
  return {
    name: "新建智能体",
    slug: `agent-${stamp}`,
  };
};

const resetAgentForm = () => {
  const defaults = editingAgentId.value ? {} : generateDefaultAgentProfile();
  Object.assign(agentForm, {
    slug: "",
    name: "",
    backend_id: getDefaultBackendId(),
    description: "",
    icon: "",
    ...defaults,
  });
  agentShareConfig.value = getInitialShareConfig();
};

const focusAgentNameInput = async () => {
  await nextTick();
  let el = agentNameInputRef.value;
  if (!el) {
    // after-open-change 可能在 input 还没挂载时触发，这里兜底
    await new Promise((resolve) => setTimeout(resolve, 50));
    el = agentNameInputRef.value;
  }
  if (!el) return;
  el.focus?.();
  el.select?.();
};

const handleAgentModalAfterOpenChange = (open) => {
  if (open && !editingAgentId.value) focusAgentNameInput();
};

const openCreate = () => {
  editingAgentId.value = null;
  agentModalActiveTab.value = "basic";
  resetAgentForm();
  agentStore.resetAgentConfig();
  showAgentModal.value = true;
  focusAgentNameInput();
};

const openEdit = async (agent) => {
  const agentId = typeof agent === "string" ? agent : agent?.id;
  if (!agentId) return;

  const detail = await agentStore.fetchAgentDetail(agentId, true);
  if (!detail?.can_manage) {
    message.warning("当前智能体不可编辑");
    return;
  }

  editingAgentId.value = detail.id;
  agentModalActiveTab.value = "basic";
  Object.assign(agentForm, {
    slug: detail.id || detail.slug || "",
    name: detail.name || "",
    backend_id: detail.backend_id || DEFAULT_AGENT_BACKEND_ID,
    description: detail.description || "",
    icon: detail.icon || "",
  });
  agentShareConfig.value = isBuiltinAgent(detail)
    ? {
        version: 2,
        read_scope: { access_level: "global", department_ids: [], user_uids: [] },
        manage_scope: null,
      }
    : detail.share_config || getInitialShareConfig();
  await agentStore.selectAgent(detail.id, { allowSubagent: true });
  captureProfileBaseline();
  showAgentModal.value = true;
};

const restoreChatAgentSelectionIfNeeded = async () => {
  if (!agentStore.selectedAgent?.is_subagent) return;
  const fallbackAgentId = (agentStore.agents || []).find((agent) => !agent.is_subagent)?.id;
  if (fallbackAgentId) await agentStore.selectAgent(fallbackAgentId);
};

const closeAgentModal = async () => {
  if (saving.value || agentIconUploading.value) return;
  showAgentModal.value = false;
  await restoreChatAgentSelectionIfNeeded();
};

const beforeAgentIconUpload = (file) => {
  if (!file.type.startsWith("image/")) {
    message.error("只能上传图片文件");
    return false;
  }

  if (file.size > MAX_IMAGE_UPLOAD_SIZE_BYTES) {
    message.error(`图片大小不能超过 ${MAX_IMAGE_UPLOAD_SIZE_MB}MB`);
    return false;
  }

  uploadAgentIcon(file);
  return false;
};

const uploadAgentIcon = async (file) => {
  agentIconUploading.value = true;
  try {
    const data = await userApi.uploadImage(file);
    agentForm.icon = data.image_url || data.url || "";
    message.success("图标上传成功");
  } catch (error) {
    message.error(error.message || "图标上传失败");
  } finally {
    agentIconUploading.value = false;
  }
};

const buildAgentPayload = () => {
  const payload = {
    name: agentForm.name.trim(),
    description: agentForm.description.trim() || null,
    icon: agentForm.icon.trim() || null,
    share_config: normalizeShareConfigForPayload(),
    is_subagent: isSubAgentBackend(agentForm.backend_id),
  };

  if (!editingAgentId.value) {
    payload.slug = agentForm.slug.trim() || undefined;
    payload.backend_id = agentForm.backend_id;
  }

  return payload;
};

const saveAgent = async () => {
  if (!agentForm.name.trim()) {
    agentModalActiveTab.value = "basic";
    message.error("请填写智能体名称");
    return;
  }

  const validation = canEditAgentShareConfig.value
    ? agentShareConfigFormRef.value?.validate?.()
    : null;
  if (validation && !validation.valid) {
    agentModalActiveTab.value = "basic";
    message.error(validation.message);
    return;
  }

  saving.value = true;
  try {
    const payload = buildAgentPayload();
    if (editingAgentId.value) {
      if (agentStore.hasConfigChanges) {
        payload.config_json = { context: agentStore.changedAgentConfig };
      }
      const updated = await agentStore.updateAgentProfile(editingAgentId.value, payload);
      captureProfileBaseline();
      emit("saved", { mode: "edit", agent: updated });
      message.success("智能体已保存");
    } else {
      const created = await agentStore.createAgent(payload);
      emit("saved", { mode: "create", agent: normalizeAgent(created) });
      message.success("智能体已创建");
    }
    showAgentModal.value = false;
    await restoreChatAgentSelectionIfNeeded();
  } catch (error) {
    message.error(error.message || "保存智能体失败");
  } finally {
    saving.value = false;
  }
};

defineExpose({
  openCreate,
  openEdit,
  close: closeAgentModal,
});
</script>
<template>
  <ElDialog
    v-model="showAgentModal"
    :title="agentModalTitle"
    width="850px"
    :before-close="closeAgentModal"
    @opened="handleAgentModalAfterOpenChange(true)"
  >
    <ElTabs v-model="agentModalActiveTab"
      ><ElTabPane
        v-for="item in agentModalMenuItems"
        :key="item.key"
        :name="item.key"
        :label="item.label"
    /></ElTabs>
    <section v-show="agentModalActiveTab === 'basic'">
      <ElForm label-position="top">
        <ElFormItem label="智能体名称" required
          ><ElInput ref="agentNameInputRef" v-model="agentForm.name"
        /></ElFormItem>
        <ElFormItem label="智能体标识"
          ><ElInput
            v-model="agentForm.slug"
            :disabled="Boolean(editingAgentId)"
            placeholder="留空自动生成"
        /></ElFormItem>
        <ElFormItem label="智能体后端"
          ><ElSelect v-model="agentForm.backend_id" :disabled="Boolean(editingAgentId)"
            ><ElOption
              v-for="option in backendOptions"
              :key="option.value"
              v-bind="option" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="描述"
          ><ElInput v-model="agentForm.description" type="textarea" :rows="3"
        /></ElFormItem>
        <ElFormItem label="图标"
          ><ElInput v-model="agentForm.icon" placeholder="图片地址" /><ElUpload
            :show-file-list="false"
            :before-upload="beforeAgentIconUpload"
            accept="image/*"
            ><ElButton :loading="agentIconUploading">上传图标</ElButton></ElUpload
          ></ElFormItem
        > </ElForm
      ><ShareConfigForm
        v-if="canEditAgentShareConfig"
        ref="agentShareConfigFormRef"
        v-model="agentShareConfig"
        :auto-select-user-dept="true"
        :allowed-access-levels="getAgentShareAllowedLevels()"
      />
    </section>
    <RuntimeConfigForm
      v-if="editingAgentId"
      v-show="isRuntimeAgentModalTab(agentModalActiveTab)"
      :segment="runtimeConfigSegment"
    />
    <template #footer
      ><ElButton :disabled="saving" @click="closeAgentModal">取消</ElButton
      ><ElButton type="primary" :loading="saving" @click="saveAgent"
        >{{ editingAgentId ? "保存" : "创建"
        }}{{ hasAnyUnsavedChanges ? "（有修改）" : "" }}</ElButton
      ></template
    >
  </ElDialog>
</template>
