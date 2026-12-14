<template>
  <details>
    <summary>配置字段映射 · {{ table.title }}</summary>
    <ElForm label-position="top" :disabled="busy" @submit.prevent="save">
      <ElButton @click="loadSources">查找已确认接口</ElButton>
      <ElSelect
        v-if="interfaces.length"
        :model-value="source"
        filterable
        placeholder="选择接口并带入修订"
        @change="chooseSource"
      >
        <ElOption v-for="o in interfaces" :key="o.id" :label="label(o)" :value="o.id" />
      </ElSelect>
      <div class="fields">
        <ElFormItem label="已确认源接口编号"
          ><ElInputNumber v-model="source" :min="1" :precision="0"
        /></ElFormItem>
        <ElFormItem label="源接口修订"
          ><ElInputNumber v-model="revision" :min="0" :precision="0"
        /></ElFormItem>
        <ElFormItem label="映射版本"><ElInput v-model.trim="version" /></ElFormItem>
        <ElFormItem label="上一映射版本 ID（选填）"
          ><ElInputNumber v-model="previous" :min="1" :precision="0"
        /></ElFormItem>
        <ElFormItem label="变更说明"><ElInput v-model.trim="note" /></ElFormItem>
      </div>
      <p>依次填写源字段，多个字段用逗号隔开。常量请先选择类型，编码按字符串原样填写。</p>
      <div v-for="r in rows" :key="r.target" class="fields">
        <span>{{ r.title }} · {{ r.target }} {{ r.needed ? "（必配）" : "" }}</span>
        <ElSelect v-model="r.operation" placeholder="选择转换" clearable>
          <ElOption v-for="(label, key) in actions" :key="key" :value="key" :label="label" />
        </ElSelect>
        <ValueInput v-if="r.operation === 'constant'" v-model="r.constant" />
        <ElSelect
          v-else-if="r.operation && available.length"
          v-model="r.chosen"
          multiple
          :multiple-limit="r.operation === 'coalesce' ? 10 : 1"
          filterable
          placeholder="按顺序选取源字段"
          ><ElOption
            v-for="o in available"
            :key="o.name"
            :value="o.name"
            :label="o.name + ' · ' + o.meaning"
        /></ElSelect>
        <ElInput v-else-if="r.operation" v-model="r.input" placeholder="源字段" />
        <div v-if="r.operation === 'code_map'">
          <div v-for="(pair, index) in r.codes" :key="index" class="pair">
            <ElInput v-model="pair.source" placeholder="本地码" /><ElInput
              v-model="pair.target"
              placeholder="省标码"
            />
            <ElButton link @click="r.codes.splice(index, 1)">移除</ElButton>
          </div>
          <ElButton @click="r.codes.push({ source: '', target: '' })">添加编码</ElButton>
        </div>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="message">{{ message }}</p>
      <ElButton native-type="submit" type="primary">登记映射版本</ElButton>
    </ElForm>
  </details>
</template>
<script setup lang="ts">
import { conditionGroups, type RequiredWhen } from "./standard-form";
import { options, label, type Item } from "./standard-form";
import ValueInput from "./value-input.vue";
import { computed, ref } from "vue";
import { api } from "../archive/intake";
import { FormIssue, operations } from "./ledger";
const emit = defineEmits<{ saved: [id: number] }>();
const props = defineProps<{
  dataset: number;
  versionId: number;
  table: {
    key: string;
    title: string;
    fields: { key: string; title: string; required: boolean; required_when?: RequiredWhen }[];
  };
}>();
const actions = {
  copy: "直接复制",
  cast: "类型转换",
  trim: "去除首尾空白",
  coalesce: "依次取非空值",
  constant: "常量",
  code_map: "编码对照",
};
const { busy, error, message, perform } = operations();
const source = ref<number>(),
  revision = ref<number>(),
  previous = ref<number>(),
  version = ref(""),
  note = ref("");
const controls = new Set(
  props.table.fields.flatMap((f) =>
    conditionGroups(f.required_when)
      .flat()
      .map((clause) => clause.field)
  )
);
const rows = ref(
  props.table.fields.map((f) => ({
    target: f.key,
    title: f.title,
    needed: f.required || !!f.required_when || controls.has(f.key),
    operation: "",
    input: "",
    chosen: [] as string[],
    constant: "" as string | boolean | number | null,
    codes: [{ source: "", target: "" }],
  }))
);
type Source = Item & { details?: { fields?: { name: string; meaning: string }[] } };
const interfaces = ref<Source[]>([]);
const available = computed(
  () =>
    interfaces.value.find((o) => o.id === source.value && o.revision === revision.value)?.details
      ?.fields ?? []
);
function loadSources() {
  return perform(async () => {
    interfaces.value = await options("/integration/inventory", {
      kind: "interface",
      status: "confirmed",
    });
    if (!interfaces.value.length) throw new FormIssue("暂无已确认接口。");
  });
}
function chooseSource(id: number) {
  source.value = id;
  revision.value = interfaces.value.find((o) => o.id === id)?.revision;
  for (const r of rows.value) {
    r.input = "";
    r.chosen = [];
  }
}
function save() {
  return perform(async () => {
    if (!source.value || revision.value == null || !version.value || !note.value)
      throw new FormIssue("请填写接口、修订、版本和说明。");
    if (rows.value.some((r) => r.needed && !r.operation)) throw new FormIssue("必配字段存在遗漏。");
    const rules = rows.value
      .filter((r) => r.operation)
      .map((r) => {
        const base = { target: r.target, operation: r.operation };
        if (r.operation === "constant") {
          if (r.constant == null) throw new FormIssue("请填写常量：" + r.title);
          return { ...base, value: r.constant };
        }
        const sources = available.value.length
          ? r.chosen
          : r.input
              .split(/[,，]/)
              .map((v) => v.trim())
              .filter(Boolean);
        if (r.operation === "coalesce" && sources.length < 2)
          throw new FormIssue("取非空规则需至少两个字段：" + r.title);
        if (r.operation !== "coalesce" && sources.length > 1)
          throw new FormIssue("该转换仅允许一个源字段：" + r.title);
        if (
          r.operation === "code_map" &&
          (!r.codes.length ||
            r.codes.some((c) => !c.source.trim() || !c.target.trim()) ||
            new Set(r.codes.map((c) => c.source)).size !== r.codes.length)
        )
          throw new FormIssue("请检查缺失或重复的编码对照：" + r.title);
        if (!sources.length) throw new FormIssue("缺少源字段：" + r.title);
        return { ...base, sources, ...(r.operation === "code_map" ? { codes: r.codes } : {}) };
      });
    if (!rules.length) throw new FormIssue("请至少配置一个字段。");
    const result = await api<{ id: number }>("/integration/standard-mappings", {
      method: "post",
      data: {
        dataset_id: props.dataset,
        dataset_version_id: props.versionId,
        table_key: props.table.key,
        source_id: source.value,
        source_revision: revision.value,
        previous_id: previous.value,
        version: version.value,
        change_note: note.value,
        rules,
      },
    });
    emit("saved", result.id);
    message.value = "映射 #" + result.id + " 已登记，请在字段映射页用合成样本试转。";
  });
}
</script>
<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(190px, 100%), 1fr));
  gap: 10px;
  margin: 12px 0;
}
.pair {
  display: flex;
  gap: 6px;
  margin-bottom: 6px;
}
</style>
