<template>
  <section class="inventory" v-loading="loading">
    <div class="toolbar">
      <h2>数据接入摸底</h2>
      <ElButton v-if="access?.edit || access?.review" @click="trialsOpen = true"
        >双版本试算</ElButton
      >
      <ElButton @click="refresh">刷新</ElButton>
    </div>
    <p v-if="failed" role="alert">台账加载失败，请核对权限后重试。</p>
    <template v-if="coverage">
      <details class="coverage" open>
        <summary>数据源与省标核对进度</summary>
        <ul>
          <li v-for="source in coverage.sources" :key="source.code">
            <span>{{ source.code }} · {{ source.name }}</span>
            <span>{{ countLabel(source) }}</span>
          </li>
          <li>
            <span>省级报送规范</span><span>{{ countLabel(coverage.provincial_dataset) }}</span>
          </li>
          <li>
            <span>评审参考资料</span><span>{{ countLabel(coverage.assessment_reference) }}</span>
          </li>
          <li>
            <span>国考参考资料</span><span>{{ countLabel(coverage.national_reference) }}</span>
          </li>
        </ul>
      </details>
      <div class="toolbar">
        <ElRadioGroup v-model="kind" @change="changeKind">
          <ElRadioButton value="interface">数据源接口</ElRadioButton>
          <ElRadioButton value="standard">标准及参考资料</ElRadioButton>
        </ElRadioGroup>
        <ElButton v-if="access?.edit" type="primary" @click="edit()">新建登记</ElButton>
        <ElButton v-if="access?.edit && kind === 'standard'" :disabled="busy" @click="seedSample"
          >登记评审样例</ElButton
        >
      </div>
      <div class="toolbar filters">
        <ElSelect v-model="group" aria-label="类别" @change="load(0)">
          <ElOption label="全部类别" value="" />
          <ElOption v-for="(label, code) in groups" :key="code" :label="label" :value="code" />
        </ElSelect>
        <ElSelect v-model="status" aria-label="状态" @change="load(0)">
          <ElOption label="全部状态" value="" />
          <ElOption v-for="(label, code) in statuses" :key="code" :label="label" :value="code" />
        </ElSelect>
      </div>
      <ElEmpty v-if="!records.length && !loading && !failed" description="暂无登记记录" />
      <article v-for="record in records" :key="record.id" class="row">
        <div>
          <strong>{{ record.title }}</strong>
          <p>{{ record.code }} · {{ groups[record.group_code] }} · {{ statuses[record.status] }}</p>
        </div>
        <ElButton link type="primary" :disabled="loading" @click="open(record.id)">查看与办理</ElButton>
      </article>
      <div v-if="offset || more" class="toolbar">
        <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!more || loading" @click="load(offset + 50)">下一页</ElButton>
      </div>
    </template>
  </section>

  <ElDialog v-model="trialsOpen" title="省标双版本试算" width="min(96vw, 900px)" destroy-on-close>
    <StandardTrials v-if="trialsOpen" />
  </ElDialog>

  <ElDialog v-model="detailOpen" title="摸底登记详情" width="min(94vw, 760px)" destroy-on-close>
    <template v-if="selected">
      <h3>{{ selected.title }}</h3>
      <p>
        {{ selected.code }} · {{ statuses[selected.status] }} · 第 {{ selected.revision }} 次修订
      </p>
      <p v-if="selected.note">{{ selected.note }}</p>
      <p v-if="selected.exclusion">拟登记为不适用</p>
      <p v-else-if="selected.missing.length" class="muted">
        待补 {{ selected.missing.join("、") }}
      </p>
      <dl class="metadata">
        <dt>类别</dt>
        <dd>
          {{ (selected.kind === "interface" ? access?.systems : purposes)?.[selected.group_code] }}
        </dd>
        <template v-for="row in description(selected)" :key="row.label">
          <dt>{{ row.label }}</dt>
          <dd>{{ row.value }}</dd>
        </template>
      </dl>
      <div v-if="selected.kind === 'interface' && sourceFields(selected).length">
        <h4>字段清单</h4>
        <ul>
          <li v-for="field in sourceFields(selected)" :key="field.name">
            {{ field.name }} · {{ field.data_type }} · {{ field.meaning
            }}<span v-if="field.code_reference"> · {{ field.code_reference }}</span>
          </li>
        </ul>
      </div>
      <div class="toolbar">
        <template v-if="access?.edit && selected.status === 'draft'">
          <ElButton @click="edit(selected)">补充登记</ElButton>
          <ElButton
            type="primary"
            :disabled="busy || !!selected.missing.length"
            @click="act('submit')"
            >提交复核</ElButton
          >
          <ElButton :disabled="busy" @click="act('submit_exclusion')">提交不适用</ElButton>
        </template>
        <ElButton
          v-if="access?.edit && selected.status === 'submitted'"
          :disabled="busy"
          @click="act('withdraw')"
          >撤回提交</ElButton
        >
        <template v-if="access?.review && selected.status === 'submitted'">
          <ElButton type="primary" :disabled="busy" @click="act('approve')">
            {{ selected.exclusion ? "确认不适用" : "确认登记" }}
          </ElButton>
          <ElButton :disabled="busy" @click="act('return')">退回补充</ElButton>
        </template>
        <ElButton
          v-if="access?.review && ['confirmed', 'excluded'].includes(selected.status)"
          :disabled="busy"
          @click="act('reopen')"
          >重开登记</ElButton
        >
      </div>
    </template>
  </ElDialog>

  <ElDialog
    v-model="formOpen"
    :title="editing ? '补充摸底登记' : '新建摸底登记'"
    width="min(94vw, 800px)"
    destroy-on-close
  >
    <ElForm label-position="top" @submit.prevent="save">
      <div class="grid">
        <ElFormItem label="登记编码"
          ><ElInput v-model="code" :disabled="!!editing" maxlength="48" placeholder="如 HIS-VISIT"
        /></ElFormItem>
        <ElFormItem label="登记名称"><ElInput v-model="title" maxlength="120" /></ElFormItem>
        <ElFormItem v-if="formKind === 'interface'" label="源系统类别">
          <ElSelect v-model="system">
            <ElOption
              v-for="(label, value) in access?.systems"
              :key="value"
              :label="label"
              :value="value"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-else label="资料用途">
          <ElSelect v-model="purpose">
            <ElOption
              v-for="(label, value) in purposes"
              :key="value"
              :label="label"
              :value="value"
            />
          </ElSelect>
        </ElFormItem>
      </div>
      <template v-if="formKind === 'interface'">
        <h4>接口说明</h4>
        <div class="grid">
          <ElFormItem v-for="field in sourceText" :key="field.key" :label="field.label">
            <ElInput v-model="sourceForm[field.key]" :maxlength="field.max" />
          </ElFormItem>
          <ElFormItem v-for="field in sourceSelect" :key="field.key" :label="field.label">
            <ElSelect v-model="sourceForm[field.key]" clearable>
              <ElOption
                v-for="(label, value) in field.options"
                :key="value"
                :label="label"
                :value="value"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="归口科室">
            <ElSelect v-model="departmentId" filterable clearable>
              <ElOption
                v-for="dept in departments"
                :key="dept.id"
                :label="dept.name"
                :value="dept.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="接口负责人">
            <ElSelect v-model="ownerId" filterable remote :remote-method="searchOwners" clearable>
              <ElOption
                v-if="ownerId && !owners.some((p) => p.id === ownerId)"
                :value="ownerId"
                :label="'人员编号 ' + ownerId"
              />
              <ElOption
                v-for="p in owners"
                :key="p.id"
                :label="p.name + ' · ' + p.username"
                :value="p.id"
              />
            </ElSelect>
            <ElButton v-if="owners.length >= 30" link @click="loadOwners(owners.length)"
              >更多人员</ElButton
            >
          </ElFormItem>
        </div>
        <h4>字段及主键</h4>
        <div v-for="(field, index) in fields" :key="index" class="field-row">
          <div class="grid">
            <ElFormItem label="字段名"><ElInput v-model="field.name" maxlength="80" /></ElFormItem>
            <ElFormItem label="数据类型"
              ><ElInput v-model="field.data_type" maxlength="120"
            /></ElFormItem>
            <ElFormItem label="业务含义"
              ><ElInput v-model="field.meaning" maxlength="250"
            /></ElFormItem>
            <ElFormItem label="值域或编码资料"
              ><ElInput v-model="field.code_reference" maxlength="250"
            /></ElFormItem>
          </div>
          <ElButton link @click="removeField(index)">移除此字段</ElButton>
        </div>
        <ElButton :disabled="fields.length >= 200" @click="addField">添加字段</ElButton>
        <div class="grid keys">
          <ElFormItem label="主键">
            <ElSelect v-model="primaryKey" multiple :multiple-limit="20">
              <ElOption v-for="field in availableFields" :key="field" :value="field" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem v-if="sourceForm.change_mode === 'watermark'" label="水位字段">
            <ElSelect v-model="watermark" clearable>
              <ElOption v-for="field in availableFields" :key="field" :value="field" />
            </ElSelect>
          </ElFormItem>
        </div>
      </template>
      <template v-else>
        <div class="grid">
          <ElFormItem v-for="field in standardText" :key="field.key" :label="field.label">
            <ElInput v-model="standardForm[field.key]" :maxlength="field.max" />
          </ElFormItem>
          <ElFormItem v-for="field in standardDates" :key="field.key" :label="field.label">
            <ElDatePicker v-model="standardForm[field.key]" value-format="YYYY-MM-DD" />
          </ElFormItem>
        </div>
      </template>
      <div class="toolbar">
        <ElButton native-type="submit" type="primary" :loading="busy" :disabled="!valid"
          >保存登记</ElButton
        >
        <ElButton @click="formOpen = false">取消</ElButton>
      </div>
    </ElForm>
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { actionReason } from "../assessment/review-ui";
import { api } from "../archive/intake";
import StandardTrials from "./standard-trials.vue";

const path = "/integration/inventory";
const trialsOpen = ref(false);
type Kind = "interface" | "standard";
type Status = "draft" | "submitted" | "confirmed" | "excluded";
type Action = "submit" | "submit_exclusion" | "approve" | "return" | "reopen" | "withdraw";
type Named = { id: number; name: string };
type Person = Named & { username: string };
type SourceField = {
  name: string;
  data_type: string;
  meaning: string;
  code_reference?: string | null;
};
type Totals = Record<Status, number>;
type Coverage = {
  sources: Array<{ code: string; name: string } & Totals>;
  provincial_dataset: Totals;
  assessment_reference: Totals;
  national_reference: Totals;
};
type Entry = {
  id: number;
  title: string;
  code: string;
  kind: Kind;
  status: Status;
  group_code: string;
  note: string | null;
  revision: number;
  exclusion: boolean;
  missing: string[];
  details: Record<string, unknown>;
};
const statuses: Record<Status, string> = {
  draft: "待补充",
  submitted: "待复核",
  confirmed: "已确认",
  excluded: "不适用",
};
const purposes: Record<string, string> = {
  provincial_dataset: "省级报送规范",
  assessment_reference: "评审参考资料",
  national_reference: "国考参考资料",
};
const sourceText = [
  { key: "product", label: "系统产品", max: 120 },
  { key: "vendor", label: "厂商或自研单位", max: 120 },
  { key: "source_version", label: "系统版本", max: 120 },
  { key: "interface_reference", label: "接口文档编号", max: 250 },
  { key: "grain", label: "记录粒度", max: 250 },
  { key: "encoding", label: "编码及口径", max: 250 },
  { key: "frequency", label: "采集频率", max: 120 },
  { key: "service_window", label: "服务窗口", max: 120 },
  { key: "failure_policy", label: "失败处理", max: 250 },
  { key: "sample_reference", label: "脱敏样例凭据", max: 250 },
];
const sourceSelect = [
  {
    key: "protocol",
    label: "协议",
    options: { database: "数据库", api: "API", file: "文件", message: "消息", other: "其他" },
  },
  {
    key: "topology",
    label: "只读接入方式",
    options: {
      data_center: "数据中心",
      read_replica: "只读副本",
      approved_source: "受控只读源",
      offline_extract: "离线导出",
    },
  },
  {
    key: "change_mode",
    label: "增量策略",
    options: { snapshot: "全量快照", watermark: "水位增量", cdc: "CDC" },
  },
  {
    key: "deletion",
    label: "删除语义",
    options: {
      snapshot_diff: "快照比对",
      tombstone: "删除标识",
      soft_delete: "软删除",
      no_deletes: "源业务不删除",
    },
  },
  {
    key: "protection",
    label: "数据保护等级",
    options: {
      metadata: "元数据",
      aggregate: "汇总",
      masked_record: "脱敏明细",
      sensitive_record: "敏感明细",
    },
  },
];
const standardText = [
  { key: "publisher", label: "发布机构", max: 120 },
  { key: "version", label: "版本", max: 120 },
  { key: "source_reference", label: "来源文件或文号", max: 250 },
  { key: "sha256", label: "来源文件 SHA-256", max: 64 },
  { key: "scope", label: "适用范围", max: 250 },
];
const standardDates = [
  { key: "published_on", label: "发布日期" },
  { key: "effective_from", label: "生效日期" },
  { key: "effective_until", label: "有效期结束" },
];
const actionLabels: Record<Action, string> = {
  submit: "提交复核",
  submit_exclusion: "提交不适用依据",
  approve: "确认登记",
  return: "退回补充",
  reopen: "重开登记",
  withdraw: "撤回提交",
};

const access = ref<{ edit: boolean; review: boolean; systems: Record<string, string> }>();
const coverage = ref<Coverage>();
const records = ref<Entry[]>([]);
const kind = ref<Kind>("interface");
const group = ref("");
const status = ref<Status | "">("");
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const busy = ref(false);
const failed = ref(false);
const selected = ref<Entry>();
const editing = ref<Entry>();
const detailOpen = ref(false);
const formOpen = ref(false);
const formKind = ref<Kind>("interface");
const code = ref("");
const title = ref("");
const system = ref("HIS");
const purpose = ref("provincial_dataset");
const sourceForm = ref<Record<string, string>>({});
const standardForm = ref<Record<string, string>>({});
const departmentId = ref<number>();
const ownerId = ref<number>();
const departments = ref<Named[]>([]);
const owners = ref<Person[]>([]);
const ownerQuery = ref("");
const fields = ref<SourceField[]>([]);
const primaryKey = ref<string[]>([]);
const watermark = ref<string>();
let loadVersion = 0;
let peopleVersion = 0;
let detailVersion = 0;
const groups = computed(
  () => (kind.value === "interface" ? access.value?.systems : purposes) ?? {}
);
const availableFields = computed(() => [
  ...new Set(fields.value.map((f) => f.name.trim()).filter(Boolean)),
]);
const valid = computed(
  () =>
    /^[A-Z0-9][A-Z0-9_-]{0,47}$/i.test(code.value.trim()) &&
    !!title.value.trim() &&
    (formKind.value !== "interface" ||
      fields.value.every((f) => f.name.trim() && f.data_type.trim() && f.meaning.trim()))
);

function countLabel(totals: Totals) {
  const items = (Object.keys(statuses) as Status[])
    .filter((state) => totals[state])
    .map((state) => statuses[state] + " " + totals[state]);
  return items.length ? items.join(" · ") : "待摸底";
}
function sourceFields(entry: Entry) {
  return (entry.details.fields ?? []) as SourceField[];
}
function description(entry: Entry) {
  const details = entry.details;
  const columns =
    entry.kind === "standard"
      ? [...standardText, ...standardDates]
      : [
          ...sourceText,
          ...sourceSelect,
          { key: "owner_id", label: "负责人编号" },
          { key: "department_id", label: "归口科室编号" },
          { key: "primary_key", label: "主键" },
          { key: "watermark_field", label: "水位字段" },
        ];
  return columns
    .filter((field) => details[field.key])
    .map((field) => {
      const value = details[field.key];
      const labels = "options" in field ? (field.options as Record<string, string>) : undefined;
      return {
        label: field.label,
        value: Array.isArray(value) ? value.join("、") : (labels?.[String(value)] ?? String(value)),
      };
    });
}
async function load(start: number) {
  const version = ++loadVersion;
  const params = {
    kind: kind.value,
    group: group.value || undefined,
    status: status.value || undefined,
    offset: start,
  };
  loading.value = true;
  failed.value = false;
  try {
    const data = await api<{ items: Entry[]; has_more: boolean }>(path, { params });
    if (version !== loadVersion) return;
    records.value = data.items;
    offset.value = start;
    more.value = data.has_more;
  } catch {
    if (version === loadVersion) {
      records.value = [];
      failed.value = true;
    }
  } finally {
    if (version === loadVersion) loading.value = false;
  }
}
async function refresh() {
  try {
    [access.value, coverage.value] = await Promise.all([
      api<typeof access.value>(path + "/options"),
      api<Coverage>(path + "/readiness"),
    ]);
    await load(offset.value);
  } catch {
    failed.value = true;
  }
}
function changeKind() {
  group.value = "";
  status.value = "";
  void load(0);
}
async function open(id: number) {
  const version = ++detailVersion;
  try {
    const data = await api<Entry>(path + "/" + id);
    if (version === detailVersion) {
      selected.value = data;
      detailOpen.value = true;
    }
  } catch {
    if (version === detailVersion) failed.value = true;
  }
}
function textFields(keys: { key: string }[], source: Record<string, unknown>) {
  return Object.fromEntries(keys.map(({ key }) => [key, String(source[key] ?? "")]));
}
function edit(entry?: Entry) {
  const details = entry?.details ?? {};
  editing.value = entry;
  formKind.value = entry?.kind ?? kind.value;
  code.value = entry?.code ?? "";
  title.value = entry?.title ?? "";
  system.value = String(
    details.system ?? (formKind.value === "interface" && group.value ? group.value : "HIS")
  );
  purpose.value = String(
    details.purpose ??
      (formKind.value === "standard" && group.value ? group.value : "provincial_dataset")
  );
  sourceForm.value = textFields([...sourceText, ...sourceSelect], details);
  standardForm.value = textFields([...standardText, ...standardDates], details);
  ownerId.value = typeof details.owner_id === "number" ? details.owner_id : undefined;
  departmentId.value =
    typeof details.department_id === "number" ? details.department_id : undefined;
  primaryKey.value = Array.isArray(details.primary_key) ? [...details.primary_key] : [];
  watermark.value =
    typeof details.watermark_field === "string" ? details.watermark_field : undefined;
  fields.value = entry ? sourceFields(entry).map((field) => ({ ...field })) : [];
  formOpen.value = true;
  if (formKind.value === "interface") {
    void api<Named[]>(path + "/departments")
      .then((rows) => {
        departments.value = rows;
      })
      .catch(() => {});
    searchOwners("");
  }
}
function searchOwners(phrase: string) {
  ownerQuery.value = phrase.trim().slice(0, 64);
  void loadOwners(0);
}
async function loadOwners(start: number) {
  const version = ++peopleVersion;
  try {
    const data = await api<Person[]>(path + "/owners", {
      params: { keyword: ownerQuery.value, offset: start },
    });
    if (version === peopleVersion) owners.value = start ? [...owners.value, ...data] : data;
  } catch {
    if (version === peopleVersion) owners.value = [];
  }
}
function addField() {
  fields.value.push({ name: "", data_type: "", meaning: "", code_reference: "" });
}
function removeField(index: number) {
  fields.value.splice(index, 1);
}
watch(availableFields, (names) => {
  primaryKey.value = primaryKey.value.filter((name) => names.includes(name));
  if (watermark.value && !names.includes(watermark.value)) watermark.value = undefined;
});
function optionalText(values: Record<string, string>) {
  return Object.fromEntries(
    Object.entries(values).map(([key, value]) => [key, value?.trim() || null])
  );
}
async function perform(task: () => Promise<Entry>) {
  if (busy.value) return;
  busy.value = true;
  try {
    const result = await task();
    selected.value = result;
    detailOpen.value = true;
    await refresh();
  } catch {
    /* The request client shows validation errors. */
  } finally {
    busy.value = false;
  }
}
function save() {
  const row = editing.value;
  const details =
    formKind.value === "interface"
      ? {
          ...optionalText(sourceForm.value),
          system: system.value,
          owner_id: ownerId.value || null,
          department_id: departmentId.value || null,
          fields: fields.value.map((field) => ({
            ...field,
            code_reference: field.code_reference?.trim() || null,
          })),
          primary_key: primaryKey.value,
          watermark_field:
            sourceForm.value.change_mode === "watermark" ? watermark.value || null : null,
        }
      : { ...optionalText(standardForm.value), purpose: purpose.value };
  void perform(async () => {
    const data = await api<Entry>(path + (row ? "/" + row.id : ""), {
      method: row ? "put" : "post",
      data: {
        revision: row?.revision,
        entry: {
          kind: formKind.value,
          code: code.value.trim().toUpperCase(),
          title: title.value.trim(),
          details,
        },
      },
    });
    formOpen.value = false;
    ElMessage.success("已保存摸底记录");
    return data;
  });
}
function seedSample() {
  void perform(() => api<Entry>(path + "/reference-sample", { method: "post" }));
}
async function act(action: Action) {
  const row = selected.value;
  if (!row) return;
  const reason = await actionReason(actionLabels[action], "填写确认依据或处理说明", 250);
  if (reason)
    void perform(() =>
      api<Entry>(path + "/" + row.id + "/actions", {
        method: "post",
        data: { action, revision: row.revision, reason },
      })
    );
}
onMounted(() => void refresh());
</script>

<style scoped>
.inventory {
  display: grid;
  gap: 12px;
  overflow-wrap: anywhere;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-block: 8px;
}
.toolbar :deep(.el-button) {
  margin: 0;
}
.toolbar h2,
p {
  margin: 0;
}
.filters :deep(.el-select) {
  width: min(100%, 15rem);
}
.coverage,
.row,
.field-row {
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  padding: 12px;
}
.coverage ul {
  padding-left: 0;
  margin-bottom: 0;
  list-style: none;
  display: grid;
  gap: 6px;
}
.coverage li,
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: space-between;
}
.row p,
.muted {
  color: var(--el-text-color-secondary);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 0 12px;
}
.metadata {
  display: grid;
  grid-template-columns: minmax(6rem, 9rem) minmax(0, 1fr);
  gap: 6px;
}
.metadata dt {
  color: var(--el-text-color-secondary);
}
.metadata dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.field-row,
.keys {
  margin-block: 10px;
}
</style>
