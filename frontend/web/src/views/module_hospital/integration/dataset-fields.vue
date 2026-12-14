<template>
  <div>
    <div class="line">
      <ElButton
        :disabled="tables.length >= 100"
        @click="
          append({ key: '', title: '', name: '', grain: '', primary_key: [], fields: [field()] })
        "
        >新建表</ElButton
      >
      <ElButton :loading="busy" @click="load">从山东省标选择</ElButton>
      <template v-if="sources.length">
        <ElSelect v-model="source" filterable placeholder="搜索技术表名">
          <ElOption
            v-for="s in sources"
            :key="s.table"
            :label="s.table + ' · ' + s.fields.length + ' 字段'"
            :value="s.table"
            :disabled="tables.some((t) => t.key === s.table)"
          />
        </ElSelect>
        <ElButton :disabled="!source || tables.length >= 100" @click="importTable"
          >添加省标表</ElButton
        >
      </template>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="table">
      <div class="line">
        <ElSelect v-model="ti" filterable @change="fi = 0"
          ><ElOption
            v-for="(t, i) in tables"
            :key="i"
            :value="i"
            :label="i + 1 + ' · ' + (t.title || '新表') + ' ' + t.key"
        /></ElSelect>
        <ElPopconfirm
          title="确认从本次编辑中移除该表？"
          @confirm="
            tables.splice(ti, 1);
            ti = fi = 0;
          "
          ><template #reference
            ><ElButton link type="danger">删除表</ElButton></template
          ></ElPopconfirm
        >
      </div>
      <div class="grid">
        <ElFormItem label="稳定表标识"><ElInput v-model.trim="table.key" /></ElFormItem>
        <ElFormItem label="技术表名"><ElInput v-model.trim="table.name" /></ElFormItem>
        <ElFormItem label="表名称"><ElInput v-model.trim="table.title" /></ElFormItem>
        <ElFormItem label="统计粒度"
          ><ElInput v-model.trim="table.grain" placeholder="如每次住院一行"
        /></ElFormItem>
        <ElFormItem label="主键（必填字段，可组合）"
          ><ElSelect v-model="table.primary_key" multiple filterable
            ><ElOption
              v-for="(f, i) in table.fields"
              :key="i"
              :value="f.key"
              :label="f.key + ' ' + f.title"
              :disabled="!f.key || !f.required" /></ElSelect
        ></ElFormItem>
      </div>
      <h4>字段字典 · {{ table.fields.length }} 个字段</h4>
      <div class="line">
        <ElSelect v-model="fi" filterable
          ><ElOption
            v-for="(f, i) in table.fields"
            :key="i"
            :value="i"
            :label="
              i +
              1 +
              ' · ' +
              f.key +
              ' ' +
              (f.title || '新增字段') +
              (!f.data_type ||
              (f.domain && !f.domainRole) ||
              conditionGroups(f.required_when).some((group) =>
                group.some((clause) => !clause.field || !clause.values.length)
              )
                ? ' · 待复核'
                : '')
            "
        /></ElSelect>
        <ElButton :disabled="fi === 0" @click="fi--">上一项</ElButton
        ><ElButton :disabled="fi + 1 >= table.fields.length" @click="fi++">下一项</ElButton>
        <ElButton
          :disabled="table.fields.length >= 300"
          @click="
            table.fields.push(field());
            fi = table.fields.length - 1;
          "
          >新增字段</ElButton
        >
        <ElPopconfirm title="确认移除该字段？" @confirm="remove"
          ><template #reference
            ><ElButton type="danger" link :disabled="table.fields.length === 1"
              >移除字段</ElButton
            ></template
          ></ElPopconfirm
        >
      </div>
      <template v-if="current">
        <p v-if="current.original">省标原文 · {{ current.original }}</p>
        <div class="grid" :key="ti + '-' + fi">
          <ElFormItem label="稳定字段标识"><ElInput v-model.trim="current.key" /></ElFormItem>
          <ElFormItem label="技术字段名"><ElInput v-model.trim="current.name" /></ElFormItem>
          <ElFormItem label="字段名称"><ElInput v-model.trim="current.title" /></ElFormItem>
          <ElFormItem label="业务含义"><ElInput v-model.trim="current.meaning" /></ElFormItem>
          <ElFormItem label="类型"
            ><ElSelect v-model="current.data_type"
              ><ElOption
                v-for="(title, key) in fieldTypes"
                :key="key"
                :label="title"
                :value="key" /></ElSelect
          ></ElFormItem>
          <ElFormItem label="单位"><ElInput v-model.trim="current.unit" /></ElFormItem>
          <ElFormItem v-if="current.data_type === 'string'" label="长度"
            ><ElInputNumber v-model="current.length" :min="1" :precision="0"
          /></ElFormItem>
          <template v-if="current.data_type === 'decimal'">
            <ElFormItem label="总精度"
              ><ElInputNumber v-model="current.precision" :min="1" :max="38" :precision="0"
            /></ElFormItem>
            <ElFormItem label="小数位"
              ><ElInputNumber v-model="current.scale" :min="0" :max="38" :precision="0"
            /></ElFormItem>
          </template>
          <ElFormItem label="填报要求">
            <ElSelect
              :model-value="
                current.required_when ? 'conditional' : current.required ? 'required' : 'optional'
              "
              @change="setRequirement"
            >
              <ElOption value="required" label="必填" :disabled="current.checkCondition" />
              <ElOption value="optional" label="选填" :disabled="current.checkCondition" />
              <ElOption value="conditional" label="条件必填" /> </ElSelect
          ></ElFormItem>
          <ConditionEditor
            v-if="current.required_when"
            v-model="current.required_when"
            :controls="controls"
            :code-set-for="codeSetFor"
          />
          <ElFormItem v-if="current.domain" :label="'原文值域 · ' + current.domain"
            ><ElSelect v-model="current.domainRole" @change="clearCode"
              ><ElOption label="绑定编码字典" value="code" /><ElOption
                label="仅为名称字段"
                value="label" /></ElSelect
          ></ElFormItem>
          <template
            v-if="
              (!current.domain || current.domainRole === 'code') &&
              ['string', 'integer'].includes(current.data_type)
            "
          >
            <ElFormItem label="代码集"
              ><ElSelect :model-value="codeId" filterable clearable @change="chooseCode"
                ><ElOption
                  v-for="c in codes"
                  :key="c.id"
                  :value="c.id"
                  :label="label(c)" /></ElSelect
            ></ElFormItem>
            <ElFormItem label="代码集版本"
              ><ElSelect
                v-model="current.code_set_version_id"
                :disabled="!codeId"
                filterable
                clearable
                ><ElOption
                  v-for="c in versions"
                  :key="c.id"
                  :value="c.id"
                  :label="label(c)" /></ElSelect
            ></ElFormItem>
          </template>
        </div>
      </template>
    </template>
  </div>
</template>
<script setup lang="ts">
import { ref, shallowRef, computed, watch, onMounted } from "vue";
import ConditionEditor from "./condition-editor.vue";
import { api } from "../archive/intake";
import {
  field,
  conditionGroups,
  type Field,
  options,
  root,
  label,
  fieldTypes,
  fromSource,
  type SourceTable,
  type Table,
  type Item,
} from "./standard-form";
import { operations } from "./ledger";
const props = defineProps<{ pins: Record<string, { code_set_id: number }> }>();
const tables = defineModel<Table[]>({ required: true });
const ti = ref(0),
  fi = ref(0),
  source = ref("");
const sources = shallowRef<SourceTable[]>([]);
const table = computed(() => tables.value[ti.value]);
const current = computed(() => table.value?.fields[fi.value]);
const controls = computed(
  () =>
    table.value?.fields.filter(
      (f) => f !== current.value && ["integer", "string"].includes(f.data_type) && f.key
    ) ?? []
);
const codes = ref<Item[]>([]),
  versions = ref<Item[]>([]),
  codeId = ref<number>();
const choices = new WeakMap<object, number>();
function codeSetFor(field: Field) {
  return choices.get(field) ?? props.pins[String(field.code_set_version_id)]?.code_set_id;
}
const { busy, error, perform } = operations();
function append(t: Table) {
  tables.value.push(t);
  ti.value = tables.value.length - 1;
  fi.value = 0;
}
function importTable() {
  const item = sources.value.find((s) => s.table === source.value);
  if (item && !tables.value.some((t) => t.key === source.value)) append(fromSource(item));
  source.value = "";
}
function load() {
  return perform(async () => {
    sources.value = (
      await api<{ tables: SourceTable[] }>(root + "datasets/sources/shandong-2026")
    ).tables;
  });
}
function remove() {
  const t = table.value!;
  t.primary_key = t.primary_key.filter((k) => k !== current.value?.key);
  t.fields.splice(fi.value, 1);
  fi.value = Math.max(0, fi.value - 1);
}
function setRequirement(value: string) {
  const f = current.value!;
  f.required = value === "required";
  if (value === "conditional") f.required_when = { field: "", values: [] };
  else delete f.required_when;
}
function clearCode() {
  if (current.value) {
    delete current.value.code_set_version_id;
    choices.delete(current.value);
  }
  codeId.value = undefined;
  versions.value = [];
}
async function fetchCodes(id?: number) {
  codeId.value = id;
  versions.value = [];
  if (!id) return;
  try {
    const result = await options(root + "code-sets/" + id + "/versions");
    if (codeId.value === id) versions.value = result;
  } catch {
    error.value = "无法读取代码集版本，请重新选择。";
  }
}
function chooseCode(id: number) {
  clearCode();
  if (id) choices.set(current.value!, id);
  void fetchCodes(id);
}
watch(
  current,
  (f) =>
    fetchCodes(
      f ? (choices.get(f) ?? props.pins[String(f.code_set_version_id)]?.code_set_id) : undefined
    ),
  { immediate: true }
);
onMounted(() =>
  perform(async () => {
    codes.value = await options(root + "code-sets");
  })
);
</script>
<style scoped>
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(215px, 100%), 1fr));
  gap: 0 12px;
}
.line {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 12px 0;
}
.line .el-select {
  width: min(100%, 375px);
}
</style>
