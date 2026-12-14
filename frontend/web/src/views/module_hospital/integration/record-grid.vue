<template>
  <div>
    <p>
      单元格默认为空值。请先选择文本、数字或布尔类型，带前导零的编码请选择文本。当前
      {{ rows.length }} / {{ limit }} 行。
    </p>
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>行号</th>
            <th v-for="f in fields" :key="f">{{ f }}</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in rows.slice(start, start + 10)" :key="start + i">
            <td>{{ start + i + 1 }}</td>
            <td v-for="f in fields" :key="f"><ValueInput v-model="row[f]!" nullable /></td>
            <td><ElButton link type="danger" @click="remove(start + i)">删除行</ElButton></td>
          </tr>
        </tbody>
      </table>
    </div>
    <ElButton :disabled="rows.length >= limit" @click="add">添加一行</ElButton>
    <ElButton :disabled="start === 0" @click="start -= 10">上一页</ElButton>
    <ElButton :disabled="start + 10 >= rows.length" @click="start += 10">下一页</ElButton>
  </div>
</template>
<script setup lang="ts">
import { ref, watch } from "vue";
import ValueInput from "./value-input.vue";
const props = defineProps<{ fields: string[]; limit: number }>();
const rows = defineModel<Record<string, string | number | boolean | null>[]>({ required: true });
const start = ref(0);
watch(
  () => rows.value.length,
  (count) => {
    if (start.value >= count) start.value = Math.floor(Math.max(0, count - 1) / 10) * 10;
  }
);
function add() {
  start.value = Math.floor(rows.value.length / 10) * 10;
  rows.value.push(Object.fromEntries(props.fields.map((f) => [f, null])));
}
function remove(index: number) {
  rows.value.splice(index, 1);
}
</script>
<style scoped>
.scroll {
  overflow: auto;
  max-height: 450px;
  margin-bottom: 12px;
}
th,
td {
  padding: 8px;
  border: 1px solid var(--el-border-color);
}
td:not(:first-child, :last-child) {
  min-width: 265px;
}
th {
  position: sticky;
  top: 0;
  background: var(--el-bg-color);
  z-index: 1;
}
</style>
