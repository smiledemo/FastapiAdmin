<template>
  <div class="conditions">
    <p>同一组条件须全部满足，任一组满足即触发必填。</p>
    <fieldset v-for="(group, groupIndex) in groups" :key="groupIndex">
      <legend>条件组 {{ groupIndex + 1 }}</legend>
      <div v-for="(clause, index) in group" :key="index" class="clause">
        <ElFormItem label="控制字段">
          <ElSelect v-model="clause.field" filterable @change="clause.values = []">
            <ElOption
              v-for="control in controls"
              :key="control.key"
              :value="control.key"
              :label="control.title + ' · ' + control.key"
              :disabled="group.some((other) => other !== clause && other.field === control.key)"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-if="advanced" label="比较方式">
          <ElSelect v-model="clause.operator">
            <ElOption label="属于值集" value="in" />
            <ElOption label="不属于值集" value="not_in" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="触发编码">
          <TriggerCodes
            v-model="clause.values"
            :code-set-id="setId(clause.field)"
            :version-id="findControl(clause.field)?.code_set_version_id"
          />
        </ElFormItem>
        <ElButton v-if="group.length > 1" link type="danger" @click="group.splice(index, 1)"
          >删除条件</ElButton
        >
      </div>
      <ElButton
        :disabled="group.length >= 10 || group.length >= controls.length"
        @click="addClause(groupIndex)"
        >添加且条件</ElButton
      >
      <ElButton v-if="groups.length > 1" link type="danger" @click="groups.splice(groupIndex, 1)"
        >删除组</ElButton
      >
    </fieldset>
    <ElButton v-if="!advanced" @click="enableGroups">启用组合条件</ElButton>
    <ElButton :disabled="groups.length >= 10" @click="addGroup">添加或条件组</ElButton>
    <p v-if="preview">触发规则 {{ preview }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { conditionGroups, conditionText, type Field, type RequiredWhen } from "./standard-form";
import TriggerCodes from "./trigger-codes.vue";

const props = defineProps<{
  controls: Field[];
  codeSetFor: (field: Field) => number | undefined;
}>();
const model = defineModel<RequiredWhen>({ required: true });
const advanced = computed(() => "any_of" in model.value);
const groups = computed(() => conditionGroups(model.value));
const preview = computed(() =>
  groups.value.every((group) => group.every((clause) => clause.field && clause.values.length))
    ? conditionText(model.value)
    : ""
);
function findControl(key: string) {
  return props.controls.find((control) => control.key === key);
}
function setId(key: string) {
  const control = findControl(key);
  return control ? props.codeSetFor(control) : undefined;
}
function enableGroups() {
  if (!("any_of" in model.value)) {
    model.value = { any_of: [[{ ...model.value, operator: "in" }]] };
  }
}
function addClause(index: number) {
  model.value = {
    any_of: groups.value.map((group, groupIndex) =>
      groupIndex === index ? [...group, { field: "", values: [], operator: "in" }] : group
    ),
  };
}
function addGroup() {
  model.value = { any_of: [...groups.value, [{ field: "", values: [], operator: "in" }]] };
}
</script>

<style scoped>
.conditions {
  grid-column: 1 / -1;
}
fieldset {
  border: 1px solid var(--el-border-color);
  margin: 0 0 12px;
}
.clause {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  align-items: end;
}
.clause :deep(.el-select) {
  width: min(245px, 100%);
}
</style>
