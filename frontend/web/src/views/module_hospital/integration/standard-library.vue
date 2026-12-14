<template>
  <section v-loading="busy" class="library">
    <h2>省标版本管理</h2>
    <ShandongSource v-if="inventory" />
    <div class="bar">
      <ElRadioGroup :model-value="kind" :disabled="busy" @change="(v) => switchTo(v as Kind)">
        <template v-for="(name, key) in names" :key="key">
          <ElRadioButton v-if="inventory || key === 'release-bundles'" :value="key">{{
            name
          }}</ElRadioButton>
        </template>
      </ElRadioGroup>
      <ElButton @click="refresh">刷新列表</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <template v-if="catalog">
      <div v-if="edit" class="bar">
        <ElInput v-model.trim="code" placeholder="目录编码" /><ElInput
          v-model.trim="title"
          placeholder="目录名称"
        />
        <ElButton :disabled="!code || !title" @click="create">新增目录</ElButton>
      </div>
      <ElTable :data="catalogs" empty-text="暂无目录">
        <ElTableColumn label="编号" prop="id" width="95" /><ElTableColumn
          label="编码"
          prop="code"
        /><ElTableColumn label="名称" prop="title" />
        <ElTableColumn width="120"
          ><template #default="{ row }"
            ><ElButton link type="primary" @click="pick(row)">版本管理</ElButton></template
          ></ElTableColumn
        >
      </ElTable>
      <LedgerPages
        :more="cm"
        :offset="co"
        :busy="busy"
        @page="(p) => perform(() => loadCatalogs(base(), p))"
      />
    </template>
    <template v-if="!catalog || selected">
      <h3>{{ selected?.title ?? names[kind] }} · 版本列表</h3>
      <StandardVersionEditor
        v-if="edit"
        :key="path() + ':' + generation"
        :kind="kind"
        :path="path()"
        @saved="saved"
        @close="generation++"
      />
      <ElTable :data="versions" empty-text="暂无版本">
        <ElTableColumn prop="id" label="版本 ID" width="100" />
        <ElTableColumn label="编号 / 范围"
          ><template #default="{ row }"
            >{{ row.code || row.table_key || selected?.code }}
            {{ row.scope_code || row.kind }}</template
          ></ElTableColumn
        >
        <ElTableColumn prop="version" label="版本号" />
        <ElTableColumn v-if="kind === 'release-bundles'" label="审批"
          ><template #default="{ row }">{{ states[row.status] }}</template></ElTableColumn
        >
        <ElTableColumn prop="created_at" label="登记时间" />
        <ElTableColumn width="90"
          ><template #default="{ row }"
            ><ElButton link type="primary" @click="open(row.id)">查看</ElButton></template
          ></ElTableColumn
        >
      </ElTable>
      <LedgerPages
        :offset="vo"
        :more="vm"
        :busy="busy"
        @page="(p) => perform(() => loadVersions(path(), p))"
      />
    </template>
    <section v-if="detail" :key="detail.id">
      <h3>{{ names[kind] }} #{{ detail.id }} · {{ detail.version }}</h3>
      <p>摘要 {{ detail.sha256 }}</p>
      <template v-if="kind === 'datasets' && selected">
        <ElSelect v-model="tableKey" filterable placeholder="选择目标表" style="max-width: 480px">
          <ElOption
            v-for="t in tables"
            :key="t.key"
            :label="t.title + ' · ' + t.key"
            :value="t.key"
          />
        </ElSelect>
        <template v-if="table">
          <p>
            {{ table.grain }} · 主键 {{ table.primary_key?.join("、") || "未指定" }} · 共
            {{ table.fields.length }} 个字段
          </p>
          <StandardMappingEditor
            v-if="edit"
            :key="table.key"
            :dataset="selected.id"
            :version-id="detail.id"
            :table="table"
          />
          <ElInput v-model.trim="keyword" placeholder="查找字段标识、名称或含义" clearable />
          <ElTable :data="filteredFields" max-height="460">
            <ElTableColumn prop="key" label="字段标识" min-width="160" />
            <ElTableColumn prop="title" label="名称" />
            <ElTableColumn prop="data_type" label="类型" />
            <ElTableColumn label="必填条件"
              ><template #default="{ row }">{{
                row.required
                  ? "必填"
                  : row.required_when
                    ? conditionText(row.required_when)
                    : "选填"
              }}</template></ElTableColumn
            >
            <ElTableColumn prop="code_set_version_id" label="值域版本 ID" />
            <ElTableColumn prop="meaning" label="含义" />
          </ElTable>
        </template>
      </template>
      <template v-if="kind === 'code-sets'">
        <div class="bar">
          <ElInput
            v-model.trim="keyword"
            placeholder="编码或名称"
            @keyup.enter="search(0)"
          /><ElButton @click="search(0)">查询值域</ElButton>
          <ElInput v-model="day" type="date" /><ElButton
            :disabled="!keyword || !day"
            @click="validate"
            >按日期核验精确编码</ElButton
          >
        </div>
        <ElTable :data="entries"
          ><ElTableColumn prop="code" label="编码" /><ElTableColumn
            prop="title"
            label="名称" /><ElTableColumn prop="status" label="状态" /><ElTableColumn
            prop="data_from"
            label="开始" /><ElTableColumn prop="data_until" label="截止"
        /></ElTable>
        <LedgerPages :more="em" :offset="eo" :busy="busy" @page="search" />
      </template>
      <template v-if="kind === 'mappings' && edit">
        <h4>样本试转</h4>
        <p>仅使用合成样本，最多 100 行。请勿粘贴原始患者信息。</p>
        <ElInput v-model="day" type="date" aria-label="试转业务日" />
        <RecordGrid v-model="sample" :fields="previewFields" :limit="100" />
        <ElButton :disabled="!day || !sample.length" @click="preview">试转样本</ElButton>
        <template v-if="previewResult">
          <p>试转通过 {{ previewResult.accepted }} / {{ previewResult.rows.length }} 行</p>
          <ElTable :data="previewResult.rows"
            ><ElTableColumn prop="row" label="原行号" /><ElTableColumn label="转换结果"
              ><template #default="{ row }"
                ><p v-for="(v, k) in row.data" :key="k">{{ k }} · {{ v ?? "空值" }}</p></template
              ></ElTableColumn
            ><ElTableColumn label="问题"
              ><template #default="{ row }"
                ><p v-for="(e, i) in row.errors" :key="i">{{ e.field }} · {{ e.code }}</p></template
              ></ElTableColumn
            ></ElTable
          >
        </template>
      </template>
      <ReleaseReview
        v-if="kind === 'release-bundles'"
        :bundle="detail"
        :edit="edit"
        :review="review"
        @changed="open(detail.id)"
      />
      <details :open="kind === 'governance-versions' || kind === 'mappings'">
        <summary>冻结定义与来源</summary>
        <EvidenceView :data="detail" />
      </details>
    </section>
  </section>
</template>
<script setup lang="ts">
import { conditionText, type RequiredWhen } from "./standard-form";
import EvidenceView from "./evidence-view.vue";
import RecordGrid from "./record-grid.vue";
import StandardVersionEditor from "./standard-version-editor.vue";
import { watch, ref, computed, onMounted } from "vue";
import { api } from "../archive/intake";
import { ledger, operations } from "./ledger";
import LedgerPages from "./ledger-pages.vue";
import StandardMappingEditor from "./standard-mapping-editor.vue";
import ShandongSource from "./shandong-source.vue";
import ReleaseReview from "./release-review.vue";
const props = defineProps<{ inventory: boolean; edit: boolean; review: boolean }>();
const names = {
  datasets: "数据集与字段",
  "code-sets": "代码集",
  mappings: "字段映射",
  "governance-versions": "质控与指标口径",
  "release-bundles": "发布组合",
};
const states: Record<string, string> = {
  draft: "草稿",
  pending_review: "待复核",
  approved: "已批准",
  returned: "已退回",
};
type Kind = keyof typeof names;
type Directory = { id: number; code: string; title: string };
type Table = {
  key: string;
  title: string;
  grain: string;
  primary_key: string[];
  fields: {
    key: string;
    name: string;
    title: string;
    meaning: string;
    required: boolean;
    required_when?: RequiredWhen;
  }[];
};
type Version = {
  id: number;
  version: string;
  sha256: string;
  revision: number;
  status: string;
  previous_id?: number;
  snapshot?: { definition: { tables?: Table[]; rules?: { sources?: string[] }[] } };
};
const kind = ref<Kind>(props.inventory ? "datasets" : "release-bundles");
const catalog = computed(() => kind.value === "datasets" || kind.value === "code-sets");
const selected = ref<Directory>(),
  detail = ref<Version>();
const code = ref(""),
  title = ref(""),
  keyword = ref(""),
  generation = ref(0),
  sample = ref<Record<string, string | number | boolean | null>[]>([]),
  day = ref(""),
  tableKey = ref("");
const previewResult = ref<{ accepted: number; rows: object[] }>();
const previewFields = computed(() => [
  ...new Set(detail.value?.snapshot?.definition.rules?.flatMap((r) => r.sources ?? []) ?? []),
]);
watch(
  [day, sample],
  () => {
    previewResult.value = undefined;
  },
  { deep: true }
);
const tables = computed(() => detail.value?.snapshot?.definition.tables ?? []);
const table = computed(() => tables.value.find((t) => t.key === tableKey.value));
const filteredFields = computed(
  () =>
    table.value?.fields.filter((f) =>
      [f.key, f.title, f.name, f.meaning]
        .join(" ")
        .toLowerCase()
        .includes(keyword.value.toLowerCase())
    ) ?? []
);
const { busy, error, message, perform } = operations();
const { items: catalogs, load: loadCatalogs, more: cm, offset: co } = ledger<Directory>();
const { items: versions, load: loadVersions, more: vm, offset: vo } = ledger<Version>();
const {
  items: entries,
  load: loadEntries,
  more: em,
  offset: eo,
} = ledger<{ code: string; title: string }>();
const base = () => "/integration/standard-" + kind.value;
const path = () => base() + (selected.value ? "/" + selected.value.id + "/versions" : "");
const record = () => path() + "/" + detail.value!.id;

function clear() {
  detail.value = undefined;
  versions.value = [];
  generation.value++;
  vo.value = 0;
  vm.value = false;
}
function switchTo(k: Kind) {
  return perform(async () => {
    kind.value = k;
    selected.value = undefined;
    catalogs.value = [];
    code.value = title.value = "";
    co.value = 0;
    cm.value = false;
    clear();
    if (catalog.value) await loadCatalogs(base());
    else await loadVersions(path());
  });
}
function refresh() {
  return perform(async () => {
    if (catalog.value) await loadCatalogs(base(), co.value);
    if (!catalog.value || selected.value) await loadVersions(path(), vo.value);
  });
}
function create() {
  return perform(async () => {
    const row = await api<Directory>(base(), {
      method: "post",
      data: { code: code.value, title: title.value },
    });
    code.value = title.value = "";
    message.value = "已登记目录 #" + row.id;
    selected.value = row;
    clear();
    await loadCatalogs(base());
    await loadVersions(path());
  });
}
function pick(row: Directory) {
  return perform(async () => {
    selected.value = row;
    clear();
    await loadVersions(path());
  });
}
function open(id: number) {
  return perform(async () => {
    detail.value = undefined;
    keyword.value = day.value = "";
    sample.value = [];
    previewResult.value = undefined;
    entries.value = [];
    em.value = false;
    eo.value = 0;
    detail.value = await api<Version>(path() + "/" + id);
    tableKey.value = tables.value[0]?.key ?? "";
    if (kind.value === "code-sets") await loadEntries(record() + "/entries");
    if (kind.value === "release-bundles") await loadVersions(path(), vo.value);
  });
}
function search(start: number) {
  return perform(() => loadEntries(record() + "/entries", start, { keyword: keyword.value }));
}
function validate() {
  return perform(async () => {
    const r = await api<{ valid: boolean; reason: string }>(record() + "/validate", {
      params: { code: keyword.value, on: day.value },
    });
    message.value = keyword.value + " · " + (r.valid ? "有效" : "无效：" + r.reason);
  });
}
function preview() {
  return perform(async () => {
    previewResult.value = undefined;
    previewResult.value = await api(record() + "/preview", {
      method: "post",
      data: { on: day.value, rows: sample.value },
    });
  });
}
function saved(id: number) {
  return perform(async () => {
    generation.value++;
    message.value = "已登记版本 #" + id;
    await loadVersions(path());
  });
}
onMounted(refresh);
</script>
<style scoped>
.library {
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin: 12px 0;
}
.bar .el-input {
  width: 220px;
}
details {
  margin: 14px 0;
}
summary {
  cursor: pointer;
}
pre {
  white-space: pre-wrap;
  max-height: 420px;
  overflow: auto;
}
[role="alert"] {
  color: var(--el-color-danger);
}
</style>
