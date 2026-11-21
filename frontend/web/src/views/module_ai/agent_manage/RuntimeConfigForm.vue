<script setup>
import { computed } from "vue";
import { useAgentStore } from "./store";
import ModelSelector from "./ModelSelector.vue";
import {
  getVisibleAgentResourceSelection,
  mergeVisibleAgentResourceSelection,
  getAgentConfigOptionValue,
  getAgentConfigOptionLabel,
} from "./agentConfigUtils";
const props = defineProps({ segment: { type: String, default: "model" } });
const store = useAgentStore();
const resourceFields = ["tools", "knowledges", "mcps", "skills", "subagents", "preload_skills"];
const entries = computed(() =>
  Object.entries(store.selectedAgent?.configurable_items || {})
    .map(([key, raw]) => [key, { ...raw, ...raw.x_oap_ui_config }])
    .filter(
      ([key, item]) =>
        !item.hide &&
        item.configurable !== false &&
        (props.segment === "tools"
          ? resourceFields.includes(key)
          : props.segment === "model"
            ? ["model", "system_prompt"].includes(key)
            : !resourceFields.includes(key) && !["model", "system_prompt"].includes(key))
    )
);
function selected(key, item) {
  return getVisibleAgentResourceSelection(
    store.agentConfig[key],
    key,
    (item.options || []).map(getAgentConfigOptionValue)
  );
}
function updateResources(key, item, value) {
  store.agentConfig[key] = mergeVisibleAgentResourceSelection(
    store.agentConfig[key],
    (item.options || []).map(getAgentConfigOptionValue),
    value
  );
}
</script>
<template>
  <ElForm label-position="top"
    ><ElFormItem v-for="[key, item] in entries" :key="key" :label="item.name || item.title || key"
      ><template v-if="key === 'model'"><ModelSelector v-model="store.agentConfig[key]" /></template
      ><ElSelect
        v-else-if="resourceFields.includes(key)"
        :model-value="selected(key, item)"
        multiple
        filterable
        clearable
        @update:model-value="updateResources(key, item, $event)"
        ><ElOption
          v-for="option in item.options || []"
          :key="getAgentConfigOptionValue(option)"
          :value="getAgentConfigOptionValue(option)"
          :label="getAgentConfigOptionLabel(option)" /></ElSelect
      ><ElSelect v-else-if="item.options?.length" v-model="store.agentConfig[key]"
        ><ElOption
          v-for="option in item.options"
          :key="getAgentConfigOptionValue(option)"
          :value="getAgentConfigOptionValue(option)"
          :label="getAgentConfigOptionLabel(option)" /></ElSelect
      ><ElSwitch
        v-else-if="['bool', 'boolean'].includes(item.type)"
        v-model="store.agentConfig[key]"
      /><ElInputNumber
        v-else-if="['int', 'float', 'number', 'integer'].includes(item.type)"
        v-model="store.agentConfig[key]"
        :min="item.min"
        :max="item.max"
      /><ElInput
        v-else
        v-model="store.agentConfig[key]"
        :type="key.includes('prompt') ? 'textarea' : 'text'"
        :rows="5"
      /><small>{{ item.description }}</small></ElFormItem
    ><ElEmpty v-if="!entries.length" description="暂无可配置项"
  /></ElForm>
</template>
