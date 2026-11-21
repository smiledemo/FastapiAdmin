import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { agentApi } from "./api";
import { isDefaultAllAgentResourceKind, normalizeAgent } from "./agentConfigUtils";
const clone = (value) => JSON.parse(JSON.stringify(value));
export const isBuiltinAgent = (agent) =>
  Boolean(
    agent?.is_builtin || agent?.id === "default-chatbot" || agent?.slug === "default-chatbot"
  );
export const useAgentStore = defineStore("managed-agents", () => {
  const agents = ref([]),
    selectedAgent = ref(null),
    agentConfig = ref({}),
    original = ref({}),
    isInitialized = ref(false);
  const changedAgentConfig = computed(() =>
    Object.fromEntries(
      Object.entries(agentConfig.value).filter(
        ([k, v]) => JSON.stringify(v) !== JSON.stringify(original.value[k])
      )
    )
  );
  const hasConfigChanges = computed(() => Object.keys(changedAgentConfig.value).length > 0);
  async function fetchAgents() {
    agents.value = ((await agentApi.getAgents({ includeSubagents: true })).agents || []).map(
      normalizeAgent
    );
    isInitialized.value = true;
  }
  async function fetchAgentDetail(id) {
    return normalizeAgent((await agentApi.getAgentDetail(id)).agent);
  }
  function applyConfigDefaults(loadedConfig, configItems) {
    const items = { ...configItems };
    Object.keys(items).forEach((key) => {
      const item = items[key]?.x_oap_ui_config
        ? { ...items[key], ...items[key].x_oap_ui_config }
        : items[key];
      const isDefaultAllList = isDefaultAllAgentResourceKind(item?.kind);
      if (loadedConfig[key] === undefined || (loadedConfig[key] === null && !isDefaultAllList)) {
        if (item.default !== undefined) loadedConfig[key] = item.default;
      }
      if (
        loadedConfig[key] !== undefined &&
        loadedConfig[key] !== null &&
        loadedConfig[key] !== "" &&
        (item?.type === "number" || item?.type === "int" || item?.type === "float")
      ) {
        const numericValue = Number(loadedConfig[key]);
        if (!Number.isNaN(numericValue)) {
          loadedConfig[key] = item.type === "int" ? Math.trunc(numericValue) : numericValue;
        }
      }
    });
    return loadedConfig;
  }

  async function selectAgent(id) {
    selectedAgent.value = await fetchAgentDetail(id);
    agentConfig.value = applyConfigDefaults(
      clone(selectedAgent.value.config_json?.context || {}),
      selectedAgent.value.configurable_items || {}
    );
    original.value = clone(agentConfig.value);
  }
  function resetAgentConfig() {
    agentConfig.value = {};
    original.value = {};
  }
  async function createAgent(payload) {
    const agent = (await agentApi.createAgent(payload)).agent;
    await fetchAgents();
    return agent;
  }
  async function updateAgentProfile(id, payload) {
    const agent = (await agentApi.updateAgent(id, payload)).agent;
    await fetchAgents();
    await selectAgent(id);
    return agent;
  }
  return {
    agents,
    selectedAgent,
    agentConfig,
    changedAgentConfig,
    hasConfigChanges,
    isInitialized,
    initialize: fetchAgents,
    fetchAgents,
    fetchAgentDetail,
    selectAgent,
    resetAgentConfig,
    createAgent,
    updateAgentProfile,
  };
});
