<template>
  <fieldset>
    <legend>{{ title }}</legend>
    <div class="line">
      <ElRadioGroup
        :model-value="term.aggregation ?? 'count'"
        @change="(v) => (term.aggregation = v as 'count' | 'sum')"
        ><ElRadioButton value="count">计数</ElRadioButton
        ><ElRadioButton value="sum">求和</ElRadioButton></ElRadioGroup
      >
      <FieldChoice
        :options="options"
        v-if="term.aggregation === 'sum'"
        v-model="term.field"
        placeholder="求和字段"
      />
    </div>
    <div v-for="(f, i) in term.filters" :key="'f' + i" class="condition">
      <FieldChoice :options="options" v-model="f.field" placeholder="筛选字段" /><ValueList
        v-model="f.values"
        :limit="300"
      />
      <ElButton link type="danger" @click="term.filters?.splice(i, 1)">移除值集</ElButton>
    </div>
    <div v-for="(r, i) in term.ranges" :key="'r' + i" class="condition">
      <FieldChoice :options="options" v-model="r.field" placeholder="区间字段" />
      <div class="line">
        <ElInputNumber
          v-model="r.minimum"
          :precision="0"
          placeholder="下界（含）"
          :controls="false"
        /><ElInputNumber
          v-model="r.below"
          :precision="0"
          placeholder="上界（不含，可空）"
          :controls="false"
        />
      </div>
      <ElCheckbox v-model="r.integer">输入必须为整数</ElCheckbox>
      <ElButton link type="danger" @click="term.ranges?.splice(i, 1)">移除区间</ElButton>
    </div>
    <ElButton :disabled="(term.filters?.length ?? 0) >= 20" @click="addFilter"
      >添加值集筛选</ElButton
    >
    <ElButton :disabled="(term.ranges?.length ?? 0) >= 10" @click="addRange">添加数值区间</ElButton>
  </fieldset>
</template>
<script setup lang="ts">
import FieldChoice from "./field-choice.vue";
import ValueList from "./value-list.vue";
import type { Term } from "./metric-definition";
defineProps<{ title: string; options?: { key: string; title?: string }[] }>();
const term = defineModel<Term>({ required: true });
function addFilter() {
  (term.value.filters ??= []).push({ field: "", values: [""] });
}
function addRange() {
  (term.value.ranges ??= []).push({ field: "", minimum: 0, integer: false });
}
</script>
<style scoped>
fieldset {
  min-width: 0;
  border: 1px solid var(--el-border-color);
  margin: 10px 0;
  border-radius: 6px;
}
.condition {
  padding: 8px 0;
  margin-bottom: 8px;
  border-top: 1px solid var(--el-border-color);
}
.line {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 0;
}
</style>
