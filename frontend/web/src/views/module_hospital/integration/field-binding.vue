<template>
  <div class="pair">
    <ElSelect :model-value="tableKey" filterable placeholder="目标表" @change="choose"
      ><ElOption v-for="t in options" :key="t.key" :label="t.title + ' · ' + t.key" :value="t.key"
    /></ElSelect>
    <ElSelect :model-value="field" filterable placeholder="目标字段" @change="(v) => (field = v)"
      ><ElOption
        v-for="f in options.find((t) => t.key === tableKey)?.fields"
        :key="f.key"
        :value="f.key"
        :label="f.title + ' · ' + f.key + ' · ' + f.data_type"
    /></ElSelect>
  </div>
</template>
<script setup lang="ts">
import type { Table } from "./standard-form";
defineProps<{ options: Table[] }>();
const tableKey = defineModel<string>("tableKey", { required: true });
const field = defineModel<string>("field", { required: true });
function choose(value: string) {
  tableKey.value = value;
  field.value = "";
}
</script>
<style scoped>
.pair {
  display: flex;
  gap: 12px;
  margin: 10px 0;
  flex-wrap: wrap;
}
.pair .el-select {
  flex: 1;
  min-width: min(230px, 100%);
}
</style>
