<template>
  <section class="editor" v-loading="busy">
    <ElButton @click="begin">{{ opened ? "重新加载选项" : "登记新版本" }}</ElButton>
    <template v-if="opened">
      <ElForm label-position="top" :disabled="busy" @submit.prevent>
        <div class="grid">
          <ElFormItem v-if="catalog" label="已确认省级报送资料及修订"
            ><ElSelect v-model="source" filterable no-data-text="请先在摸底台账确认省级报送资料"
              ><ElOption
                v-for="o in sources"
                :key="o.id"
                :value="o.id"
                :label="label(o)" /></ElSelect
          ></ElFormItem>
          <template v-else>
            <ElFormItem label="数据集"
              ><ElSelect :model-value="dataset" filterable @change="chooseDataset"
                ><ElOption
                  v-for="o in datasets"
                  :key="o.id"
                  :value="o.id"
                  :label="label(o)" /></ElSelect
            ></ElFormItem>
            <ElFormItem label="冻结数据集版本"
              ><ElSelect :model-value="target" filterable @change="chooseTarget"
                ><ElOption
                  v-for="o in versions"
                  :key="o.id"
                  :value="o.id"
                  :label="label(o)" /></ElSelect
            ></ElFormItem>
          </template>
          <template v-if="kind !== 'mappings'">
            <ElFormItem v-if="!catalog" label="业务编码"
              ><ElInput v-model.trim="code" placeholder="大写字母、数字、下划线或横线"
            /></ElFormItem>
            <ElFormItem label="版本号"><ElInput v-model.trim="version" /></ElFormItem>
            <ElFormItem label="上一版本（可选）"
              ><ElSelect v-model="previous" :disabled="!!copied" clearable filterable
                ><ElOption
                  v-for="o in history"
                  :key="o.id"
                  :value="o.id"
                  :label="label(o)" /></ElSelect
            ></ElFormItem>
            <ElFormItem v-if="kind !== 'code-sets'" label="变更类别"
              ><ElSelect v-model="change"
                ><ElOption
                  v-for="(title, key) in changeKinds"
                  :key="key"
                  :value="key"
                  :label="title" /></ElSelect
            ></ElFormItem>
            <ElFormItem label="变更说明"
              ><ElInput v-model.trim="note" maxlength="250"
            /></ElFormItem>
            <ElFormItem label="适用开始日（含）"
              ><ElInput v-model="dates.data_from" type="date"
            /></ElFormItem>
            <ElFormItem label="适用截止日（含）"
              ><ElInput v-model="dates.data_until" type="date"
            /></ElFormItem>
          </template>
        </div>
        <ElButton v-if="catalog && previous && !tables.length && !entries.length" @click="copyPrior"
          >从上一版带入{{ kind === "datasets" ? "表和字段" : "全部编码" }}</ElButton
        >
        <p v-if="copied">已带入版本 #{{ copied }}。请重新确认来源、日期及变更说明。</p>
        <DatasetFields v-if="kind === 'datasets'" v-model="tables" :pins="pins" />
        <CodeEntries
          v-else-if="kind === 'code-sets'"
          v-model="entries"
          @source="(v) => (note = note ? note + ' · ' + v : v)"
        />
        <template v-else-if="kind === 'governance-versions'">
          <ElRadioGroup v-model="category" @change="loadMetrics"
            ><ElRadioButton value="quality">目标质控</ElRadioButton
            ><ElRadioButton value="caliber">指标口径</ElRadioButton></ElRadioGroup
          >
          <template v-if="category === 'quality'">
            <ElCheckbox v-model="empty">允许空批次</ElCheckbox>
            <article v-for="(r, i) in rules" :key="i">
              <div class="grid">
                <ElFormItem label="规则编号"><ElInput v-model.trim="r.id" /></ElFormItem>
                <ElFormItem label="检查类型"
                  ><ElSelect v-model="r.kind"
                    ><ElOption v-for="(v, k) in checks" :key="k" :value="k" :label="v" /></ElSelect
                ></ElFormItem>
                <ElFormItem label="允许异常行数"
                  ><ElInputNumber v-model="r.max_unexpected" :precision="0" :min="0" :max="100000"
                /></ElFormItem>
                <template v-if="r.kind === 'between'">
                  <ElFormItem label="数值下限"><ElInputNumber v-model="r.minimum" /></ElFormItem>
                  <ElFormItem label="数值上限"><ElInputNumber v-model="r.maximum" /></ElFormItem>
                </template>
              </div>
              <FieldBinding
                :options="targets"
                v-model:table-key="r.table_key"
                v-model:field="r.field"
              />
              <ValueList v-if="r.kind === 'in_set'" v-model="r.values" integer />
              <ElButton link type="danger" @click="rules.splice(i, 1)">删除规则</ElButton>
            </article>
            <ElButton :disabled="!target || rules.length >= 32" @click="rules.push(blankRule())"
              >添加质控规则</ElButton
            >
          </template>
          <template v-else>
            <div class="grid">
              <ElFormItem label="指标"
                ><ElSelect filterable :model-value="metric" @change="chooseMetric"
                  ><ElOption
                    v-for="o in metrics"
                    :key="o.id"
                    :value="o.id"
                    :label="label(o)" /></ElSelect
              ></ElFormItem>
              <ElFormItem label="已发布版本"
                ><ElSelect :model-value="metricVersion" @change="chooseMetricVersion"
                  ><ElOption
                    v-for="o in metricVersions"
                    :key="o.id"
                    :value="o.id"
                    :label="'第 ' + o.number + ' 版 · #' + o.id" /></ElSelect
              ></ElFormItem>
            </div>
            <p>业务日期与去重字段自动列出，请绑定目标表及字段。</p>
            <article v-for="(r, i) in bindings" :key="i">
              <ElInput
                v-model.trim="r.input"
                :disabled="i < requiredInputs"
                placeholder="指标输入名"
              />
              <FieldBinding
                :options="targets"
                v-model:table-key="r.table_key"
                v-model:field="r.field"
              />
              <ElButton v-if="i >= requiredInputs" link @click="bindings.splice(i, 1)"
                >移除输入</ElButton
              >
            </article>
            <ElButton
              :disabled="!metricVersion || bindings.length >= 200"
              @click="bindings.push({ input: '', table_key: '', field: '' })"
              >添加指标输入</ElButton
            >
          </template>
        </template>
        <template v-else-if="kind === 'release-bundles'">
          <div class="grid">
            <ElFormItem label="执行范围编码"><ElInput v-model.trim="scope" /></ElFormItem>
            <ElFormItem label="执行环境编号"><ElInput v-model.trim="environment" /></ElFormItem>
            <ElFormItem label="接收时间（本机时区，可选）"
              ><ElInput v-model="received" type="datetime-local"
            /></ElFormItem>
            <ElFormItem v-for="(title, k) in componentLabels" :key="k" :label="title"
              ><ElSelect
                v-model="selected[k]"
                multiple
                filterable
                no-data-text="该数据集版本还没有可用组件"
                ><ElOption
                  v-for="o in components[k]"
                  :key="o.id"
                  :label="label(o)"
                  :value="o.id" /></ElSelect
            ></ElFormItem>
          </div>
        </template>
      </ElForm>
      <template v-if="kind === 'mappings'">
        <ElSelect v-model="tableKey" filterable placeholder="选择目标表"
          ><ElOption
            v-for="t in targets"
            :key="t.key"
            :label="t.title + ' · ' + t.key"
            :value="t.key"
        /></ElSelect>
        <StandardMappingEditor
          v-if="chosen && dataset && target"
          :key="target + '-' + chosen.key"
          :table="chosen"
          :dataset="dataset"
          :version-id="target"
          @saved="(id) => emit('saved', id)"
        />
      </template>
      <p v-if="error" role="alert">{{ error }}</p>
      <ElPopconfirm
        v-if="kind !== 'mappings'"
        title="确认登记并冻结当前版本？修改时需创建新版本。"
        @confirm="save"
        ><template #reference
          ><ElButton type="primary" :disabled="busy">登记版本</ElButton></template
        ></ElPopconfirm
      >
      <ElPopconfirm title="放弃本次未保存的编辑？" @confirm="emit('close')"
        ><template #reference><ElButton>取消编辑</ElButton></template></ElPopconfirm
      >
    </template>
  </section>
</template>
<script setup lang="ts">
import { ref, computed, reactive } from "vue";
import { api } from "../archive/intake";
import { FormIssue, operations } from "./ledger";
import {
  options,
  root,
  changeKinds,
  label,
  period,
  tablesPayload,
  entriesPayload,
  rulePayload,
  type Entry,
  type Table,
  type Binding,
  type Target,
  type Item,
} from "./standard-form";
import DatasetFields from "./dataset-fields.vue";
import CodeEntries from "./code-entries.vue";
import StandardMappingEditor from "./standard-mapping-editor.vue";
import FieldBinding from "./field-binding.vue";
import ValueList from "./value-list.vue";
const props = defineProps<{ kind: string; path: string }>();
const emit = defineEmits<{ saved: [id: number]; close: [] }>();
const { error, busy, perform } = operations();
const catalog = ["datasets", "code-sets"].includes(props.kind);
const opened = ref(false),
  source = ref<number>(),
  dataset = ref<number>(),
  target = ref<number>(),
  previous = ref<number>(),
  metric = ref<number>(),
  metricVersion = ref<number>();
const code = ref(""),
  version = ref(""),
  note = ref(""),
  change = ref("official_change"),
  dates = reactive({ data_from: "", data_until: "" });
const sources = ref<Item[]>([]),
  history = ref<Item[]>([]),
  datasets = ref<Item[]>([]),
  versions = ref<Item[]>([]),
  metrics = ref<Item[]>([]),
  metricVersions = ref<Item[]>([]);
const tables = ref<Table[]>([]),
  entries = ref<Entry[]>([]),
  targets = ref<Table[]>([]),
  tableKey = ref("");
const chosen = computed(() => targets.value.find((t) => t.key === tableKey.value));
const checks = { not_null: "非空", unique: "唯一", between: "数值区间", in_set: "允许值集" };
const category = ref("quality"),
  empty = ref(false),
  rules = ref<Target[]>([]),
  bindings = ref<Binding[]>([]),
  requiredInputs = ref(0);
const scope = ref(""),
  environment = ref(""),
  received = ref("");
const componentLabels = {
  mapping_ids: "映射版本",
  quality_ids: "质控版本",
  caliber_ids: "指标口径版本",
};
type Component = keyof typeof componentLabels;
const components = reactive<Record<Component, Item[]>>({
  mapping_ids: [],
  quality_ids: [],
  caliber_ids: [],
});
const selected = reactive<Record<Component, number[]>>({
  mapping_ids: [],
  quality_ids: [],
  caliber_ids: [],
});
function blankRule(): Target {
  return { id: "", field: "", table_key: "", kind: "not_null", max_unexpected: 0, values: [""] };
}
function loadMetrics() {
  if (category.value === "caliber") {
    return perform(async () => {
      metrics.value = await options("/metrics");
    });
  }
}
function begin() {
  return perform(async () => {
    opened.value = true;
    if (catalog) {
      sources.value = await options("/integration/inventory", {
        kind: "standard",
        group: "provincial_dataset",
        status: "confirmed",
      });
      history.value = await options(props.path);
    } else {
      datasets.value = await options(root + "datasets");
      if (category.value === "caliber") metrics.value = await options("/metrics");
    }
  });
}
const pins = ref<Record<string, { code_set_id: number }>>({});
const copied = ref<number>();
function copyPrior() {
  return perform(async () => {
    const id = previous.value;
    if (!id || tables.value.length || entries.value.length) return;
    const url = props.path + "/" + id;
    if (props.kind === "datasets") {
      const result = await api<{
        snapshot: {
          definition: { tables: Table[] };
          code_sets?: Record<string, { code_set_id: number }>;
        };
      }>(url);
      pins.value = result.snapshot.code_sets ?? {};
      tables.value = structuredClone(result.snapshot.definition.tables);
    } else {
      const result = await api<{ entries: Entry[] }>(url + "/editable-copy");
      entries.value = structuredClone(result.entries);
    }
    copied.value = id;
  });
}
function clearTarget() {
  target.value = undefined;
  targets.value = [];
  tableKey.value = "";
  rules.value = [];
  bindings.value = [];
  metric.value = metricVersion.value = undefined;
  metricVersions.value = [];
  for (const k of Object.keys(componentLabels) as Component[]) {
    components[k] = [];
    selected[k] = [];
  }
}
function chooseDataset(id: number) {
  return perform(async () => {
    clearTarget();
    versions.value = [];
    dataset.value = id;
    previous.value = undefined;
    history.value = [];
    versions.value = await options(root + "datasets/" + id + "/versions");
    if (props.kind !== "mappings") history.value = await options(props.path, { dataset_id: id });
  });
}
function chooseTarget(id: number) {
  return perform(async () => {
    clearTarget();
    const data = await api<{ snapshot: { definition: { tables: Table[] } } }>(
      root + "datasets/" + dataset.value + "/versions/" + id
    );
    targets.value = data.snapshot.definition.tables;
    if (props.kind === "release-bundles") {
      const params = { dataset_id: dataset.value };
      const mappings = await options(root + "mappings", params),
        governance = await options(root + "governance-versions", params);
      components.mapping_ids = mappings.filter((o) => o.dataset_version_id === id);
      components.quality_ids = governance.filter(
        (o) => o.dataset_version_id === id && o.kind === "quality"
      );
      components.caliber_ids = governance.filter(
        (o) => o.dataset_version_id === id && o.kind === "caliber"
      );
    }
    target.value = id;
  });
}
function chooseMetric(id: number) {
  return perform(async () => {
    metric.value = id;
    metricVersion.value = undefined;
    bindings.value = [];
    metricVersions.value = [];
    metricVersions.value = (await options("/metrics/" + id, {}, true)).filter(
      (o) => o.published_at
    );
  });
}
function chooseMetricVersion(id: number) {
  return perform(async () => {
    metricVersion.value = undefined;
    bindings.value = [];
    const data = await api<{ formula: { business_date: string; dedupe_keys: string[] } }>(
      "/metrics/" + metric.value + "/versions/" + id
    );
    const keys = [...new Set([data.formula.business_date, ...data.formula.dedupe_keys])];
    bindings.value = keys.map((input) => ({ input, table_key: "", field: "" }));
    requiredInputs.value = keys.length;
    metricVersion.value = id;
  });
}
function payload() {
  if (!version.value || !note.value) throw new FormIssue("请填写版本号和变更说明。");
  const base = {
    version: version.value,
    previous_id: previous.value || null,
    change_note: note.value,
    ...period(dates),
  };
  if (catalog) {
    const item = sources.value.find((o) => o.id === source.value);
    if (!item) throw new FormIssue("请先选择已确认的报送资料。");
    if (note.value.length > 250) throw new FormIssue("变更说明不可超过 250 字。");
    const record = { ...base, source_id: item.id, source_revision: item.revision };
    return props.kind === "datasets"
      ? { ...record, change_kind: change.value, tables: tablesPayload(tables.value) }
      : { ...record, entries: entriesPayload(entries.value) };
  }
  if (!dataset.value || !target.value || !code.value)
    throw new FormIssue("请填写编码并选择数据集和版本。");
  const record = {
    ...base,
    code: code.value,
    dataset_id: dataset.value,
    dataset_version_id: target.value,
    change_kind: change.value,
  };
  if (props.kind === "release-bundles") {
    if (!scope.value || !environment.value || Object.values(selected).some((ids) => !ids.length))
      throw new FormIssue("请填写范围和执行环境，并选择映射、质控及口径版本。");
    return {
      ...record,
      ...selected,
      scope_code: scope.value,
      environment_ref: environment.value,
      received_at: received.value ? new Date(received.value).toISOString() : null,
    };
  }
  if (category.value === "quality") {
    if (!rules.value.length) throw new FormIssue("请添加质控规则。");
    return {
      ...record,
      kind: "quality",
      allow_empty: empty.value,
      rules: rules.value.map(rulePayload),
    };
  }
  if (
    !metricVersion.value ||
    !bindings.value.length ||
    bindings.value.some((b) => !b.input || !b.table_key || !b.field)
  )
    throw new FormIssue("请完成指标版本及输入绑定。");
  return {
    ...record,
    kind: "caliber",
    metric_definition_id: metric.value,
    metric_version_id: metricVersion.value,
    bindings: bindings.value,
  };
}
function save() {
  return perform(async () => {
    const row = await api<Item>(props.path, { method: "post", data: payload(), timeout: 90000 });
    emit("saved", row.id);
  });
}
</script>
<style scoped>
.editor {
  margin: 16px 0;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(245px, 100%), 1fr));
  gap: 0 14px;
  margin-top: 14px;
}
article {
  border: 1px solid var(--el-border-color);
  padding: 12px;
  margin: 12px 0;
}
[role="alert"] {
  color: var(--el-color-danger);
}
</style>
