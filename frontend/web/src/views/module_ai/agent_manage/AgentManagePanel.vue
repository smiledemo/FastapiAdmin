<script setup>
import { computed, onMounted, ref } from "vue";
import { message, Modal } from "../extensions/components/support";
import { useRouter } from "vue-router";

import { agentApi } from "./api";
import AgentEditModal from "./AgentEditModal.vue";
import { isBuiltinAgent, useAgentStore } from "./store";
import { normalizeAgent, normalizeAgentBackendOption } from "./agentConfigUtils";
import { getShareConfigLabel } from "../extensions/components/support";

const agentStore = useAgentStore();
const router = useRouter();
const agentLoading = ref(false);
const searchQuery = ref("");

const agentBackendOptions = ref([]);
const managedAgents = ref([]);
const agentEditModalRef = ref(null);

const filteredAgents = computed(() => {
  const keyword = searchQuery.value.trim().toLowerCase();
  const list = managedAgents.value || [];
  const filtered = keyword
    ? list.filter(
        (agent) =>
          String(agent.name || "")
            .toLowerCase()
            .includes(keyword) ||
          String(agent.id || "")
            .toLowerCase()
            .includes(keyword) ||
          String(agent.backend_id || "")
            .toLowerCase()
            .includes(keyword)
      )
    : list;
  return [...filtered].sort((a, b) => {
    if (isBuiltinAgent(a) !== isBuiltinAgent(b)) return isBuiltinAgent(a) ? -1 : 1;
    return String(a.name || a.id).localeCompare(String(b.name || b.id), "zh-CN");
  });
});

const groupedAgents = computed(() => {
  const agents = filteredAgents.value.filter((agent) => !agent.is_subagent);
  const subagents = filteredAgents.value.filter((agent) => agent.is_subagent);
  return [
    { key: "agents", title: "智能体", agents },
    { key: "subagents", title: "子智能体", agents: subagents },
  ].filter((group) => group.agents.length > 0);
});

const agentStats = computed(() => ({
  total: managedAgents.value.length,
  builtin: managedAgents.value.filter(isBuiltinAgent).length,
  manageable: managedAgents.value.filter((agent) => agent.can_manage).length,
  global: managedAgents.value.filter(
    (agent) => (agent.share_config?.read_scope || agent.share_config)?.access_level === "global"
  ).length,
}));
const canManageAgent = (agent) => !!agent?.can_manage;

/** 返回智能体共享范围的简短展示文案。 */
const getAgentShareLabel = (agent) => getShareConfigLabel(agent?.share_config);

// ============ Agent Operations ============
const loadAgentBackends = async () => {
  try {
    const response = await agentApi.getAgentBackends();
    agentBackendOptions.value = (response.backends || []).map(normalizeAgentBackendOption);
  } catch (error) {
    message.error(error.message || "加载智能体后端失败");
  }
};

const loadAgents = async () => {
  agentLoading.value = true;
  try {
    const response = await agentApi.getAgents({ includeSubagents: true });
    managedAgents.value = (response.agents || []).map(normalizeAgent);
  } catch (error) {
    message.error(error.message || "加载智能体失败");
  } finally {
    agentLoading.value = false;
  }
};

const openCreateAgentModal = () => {
  agentEditModalRef.value?.openCreate();
};

const openEditAgentModal = (agent) => {
  if (!canManageAgent(agent)) return;
  agentEditModalRef.value?.openEdit(agent);
};

const openAgentChat = (agent) => {
  if (!agent?.id || agent.is_subagent) return;
  router.push({ name: "ManagedAgentChat", query: { agent_id: agent.id } });
};

const refreshAgentLists = async () => {
  await Promise.all([loadAgents(), agentStore.fetchAgents()]);
};

const deleteAgent = async (agent) => {
  if (isBuiltinAgent(agent)) {
    message.warning("内置智能体不能删除");
    return;
  }
  Modal.confirm({
    title: `删除 ${agent.name}`,
    content: "删除后不可恢复，已绑定该智能体的历史对话仍保留原始绑定信息。",
    okText: "删除",
    okType: "danger",
    cancelText: "取消",
    async onOk() {
      try {
        await agentApi.deleteAgent(agent.id);
        await refreshAgentLists();
        message.success("智能体已删除");
      } catch (error) {
        message.error(error.message || "删除智能体失败");
      }
    },
  });
};

onMounted(async () => {
  await Promise.all([loadAgentBackends(), loadAgents()]);
});

defineExpose({
  loading: agentLoading,
  stats: agentStats,
  refresh: loadAgents,
});
</script>
<template>
  <section v-loading="agentLoading">
    <div class="manage-toolbar">
      <ElInput v-model="searchQuery" clearable placeholder="搜索智能体..." /><ElButton
        :disabled="agentLoading"
        @click="loadAgents"
        >刷新</ElButton
      ><ElButton type="primary" @click="openCreateAgentModal">新增智能体</ElButton>
    </div>
    <div class="manage-stats">
      {{ agentStats.total }} 个智能体 · {{ agentStats.global }} 个全局 ·
      {{ agentStats.builtin }} 个内置 · {{ agentStats.manageable }} 个可管理
    </div>
    <ElEmpty
      v-if="!groupedAgents.length"
      :description="searchQuery ? '没有匹配的智能体' : '暂无智能体'"
    />
    <section v-for="group in groupedAgents" :key="group.key">
      <h3>{{ group.title }}</h3>
      <div class="agent-grid">
        <ElCard v-for="agent in group.agents" :key="agent.id" shadow="hover">
          <div class="agent-heading">
            <ElAvatar :src="agent.icon">{{ agent.name?.slice(0, 1) }}</ElAvatar>
            <div>
              <strong>{{ agent.name }}</strong
              ><small>{{ agent.slug || agent.id }}</small>
            </div>
          </div>
          <p>{{ agent.description || "暂无描述" }}</p>
          <ElTag type="info">{{ getAgentShareLabel(agent) }}</ElTag>
          <div class="agent-actions">
            <ElButton v-if="!agent.is_subagent" link type="primary" @click="openAgentChat(agent)"
              >去对话</ElButton
            ><template v-if="canManageAgent(agent)"
              ><ElButton link @click="openEditAgentModal(agent)">编辑</ElButton
              ><ElButton
                link
                type="danger"
                :disabled="isBuiltinAgent(agent)"
                @click="deleteAgent(agent)"
                >删除</ElButton
              ></template
            >
          </div>
        </ElCard>
      </div>
    </section>
    <AgentEditModal
      ref="agentEditModalRef"
      :backend-options="agentBackendOptions"
      @saved="refreshAgentLists"
    />
  </section>
</template>
