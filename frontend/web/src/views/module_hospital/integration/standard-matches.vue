<template>
  <section v-loading="busy" class="matches-panel">
    <h4>院省明细匹配</h4>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="requirements">
      <p>
        {{ requirements.alignment.organisation_ref }} · {{ requirements.alignment.business_on }} ·
        {{ requirements.alignment.table_key }} · {{ requirements.warehouse_rows }} 条院端标准记录
      </p>
      <p>主键字段 {{ requirements.primary_key.join("、") }}</p>
      <details v-if="requirements.receipt">
        <summary>明细字段标识</summary>
        <p>{{ requirements.fields.join("、") }}</p>
      </details>
      <p v-if="!requirements.receipt">省端最终反馈尚未登记，可先核验院端快照。</p>
      <div class="match-actions">
        <ElButton :disabled="busy" @click="warehouseOnly">核验院端快照</ElButton>
        <ElButton v-if="requirements.receipt" :disabled="busy" @click="templateFile"
          >下载明细模板</ElButton
        >
        <ElButton :disabled="busy" @click="reload">刷新范围与结果</ElButton>
      </div>
      <details v-if="requirements.receipt">
        <summary>表格录入省端明细</summary>
        <p>仅录入经授权的反馈。日期和小数请用文本，整数请选择数字。核对提交后清除本次录入行。</p>
        <ElInput v-model.trim="sourceRef" placeholder="来源凭据编号" /><ElInput
          v-model.trim="purpose"
          placeholder="核对用途"
        />
        <ElSelect
          v-model="groupFields"
          filterable
          multiple
          :multiple-limit="4"
          placeholder="分组字段（选填）"
          ><ElOption v-for="f in requirements.fields" :key="f" :value="f" :label="f"
        /></ElSelect>
        <RecordGrid v-model="rows" :fields="requirements.fields" :limit="1000" />
        <ElButton :disabled="busy || !sourceRef || !purpose || !rows.length" @click="submitRows"
          >按录入行核对</ElButton
        >
      </details>
      <ElForm v-if="requirements.receipt" label-position="top" @submit.prevent="upload()">
        <ElFormItem label="可选批量导入或复现原明细文件">
          <input type="file" accept=".json,application/json" :disabled="busy" @change="pick" />
        </ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="busy || !file">
          核对院省明细
        </ElButton>
      </ElForm>
    </template>
    <div v-if="runs.length" class="match-actions">
      <ElSelect v-model="openId" aria-label="核对运行" :disabled="busy" @change="open">
        <ElOption v-for="run in runs" :key="run.id" :value="run.id" :label="label(run)" />
      </ElSelect>
      <ElButton :disabled="busy || !runOffset" @click="browse(runOffset - 50)">上一页运行</ElButton>
      <ElButton :disabled="busy || !moreRuns" @click="browse(runOffset + 50)">下一页运行</ElButton>
    </div>
    <section v-if="findings">
      <p v-if="selectedRun?.parameters?.replay_of">
        复现原运行 #{{ selectedRun.parameters.replay_of }} ·
        {{ selectedRun.parameters.replay_result === "matched" ? "结果一致" : "结果有差异" }}
      </p>
      <ElButton
        v-if="selectedRun?.mode === 'province_detail' && requirements?.receipt"
        :disabled="busy || !file"
        @click="upload(selectedRun.id)"
      >
        用已选择的原明细复现本轮
      </ElButton>
      <p aria-live="polite">
        院端 {{ findings.summary.hospital_rows }} 行 ·
        <template v-if="findings.summary.province_rows == null">省端明细待取得</template>
        <template v-else>
          省端明细 {{ findings.summary.province_rows }} 行 · 需核对
          {{ findings.summary.finding_count }} 组
        </template>
        <span v-if="findings.summary.receipt_reported_rows != null">
          · 最终反馈登记 {{ findings.summary.receipt_reported_rows }} 条
        </span>
      </p>
      <ul v-if="findings.summary.groups" class="match-totals">
        <li v-for="(count, kind) in findings.summary.groups" :key="kind">
          {{ kinds[kind] || kind }} {{ count }} 组
        </li>
      </ul>
      <div v-if="findings.summary.province_rows != null" class="match-actions">
        <ElSelect
          v-model="findingKind"
          aria-label="按匹配结果筛选"
          :disabled="busy"
          @change="find(0)"
        >
          <ElOption label="全部待核对" value="" />
          <ElOption v-for="(label, key) in kinds" :key="key" :label="label" :value="key" />
        </ElSelect>
      </div>
      <ElTable v-if="findings.items.length" :data="findings.items" max-height="310">
        <ElTableColumn label="差异编号" width="90">
          <template #default="{ row }">#{{ row.finding_no }}</template>
        </ElTableColumn>
        <ElTableColumn label="匹配结果" min-width="140">
          <template #default="{ row }">{{ kinds[row.kind] || row.kind }}</template>
        </ElTableColumn>
        <ElTableColumn label="院端行号" min-width="115">
          <template #default="{ row }">{{ row.hospital_rows.join("、") || "—" }}</template>
        </ElTableColumn>
        <ElTableColumn label="省端行号" min-width="115">
          <template #default="{ row }">{{ row.province_rows.join("、") || "—" }}</template>
        </ElTableColumn>
        <ElTableColumn label="变化字段及校验异常" min-width="205">
          <template #default="{ row }">
            <span>{{ row.fields.join("、") }}</span>
            <span v-if="row.field_count > row.fields.length"> 等 {{ row.field_count }} 项</span>
            <ul v-if="row.field_errors.length">
              <li v-for="(item, index) in row.field_errors" :key="index">
                {{ item.side === "hospital" ? "院端" : "省端" }}第 {{ item.row }} 行 ·
                {{ item.field }} · {{ errors[item.code] || item.code }}
              </li>
            </ul>
            <span v-if="row.field_error_count > row.field_errors.length"
              >共 {{ row.field_error_count }} 项校验异常</span
            >
          </template>
        </ElTableColumn>
      </ElTable>
      <p v-else-if="findings.summary.province_rows != null">当前筛选无明细。</p>
      <div v-if="findingOffset || findings.has_more" class="match-actions">
        <ElButton :disabled="busy || !findingOffset" @click="find(findingOffset - 50)"
          >上一页明细</ElButton
        >
        <ElButton :disabled="busy || !findings.has_more" @click="find(findingOffset + 50)"
          >下一页明细</ElButton
        >
      </div>
      <template v-if="openId && findings.summary.finding_count">
        <ElButton :disabled="busy" @click="attributionsOpen = !attributionsOpen">
          {{ attributionsOpen ? "收起差异归因" : "差异归因" }}
        </ElButton>
        <StandardAttributions
          v-if="attributionsOpen"
          :key="openId"
          :submission-id="props.submissionId"
          :run-id="openId"
        />
      </template>
    </section>
  </section>
</template>

<script setup lang="ts">
import RecordGrid from "./record-grid.vue";
import { computed, onMounted, ref } from "vue";
import { actionReason } from "../assessment/review-ui";
import { api, newKey, sha256 } from "../archive/intake";
import StandardAttributions from "./standard-attributions.vue";

type Alignment = {
  organisation_ref: string;
  business_on: string;
  table_key: string;
  grain: string;
  dispatch_ref: string | null;
  package_sha256: string;
  bundle_sha256: string;
};
type Requirements = {
  alignment: Alignment;
  primary_key: string[];
  fields: string[];
  warehouse_rows: number;
  receipt: { id: number; artifact_sha256: string } | null;
};
type Summary = {
  hospital_rows: number;
  province_rows: number | null;
  receipt_reported_rows?: number | null;
  finding_count: number;
  groups?: Record<string, number>;
};
type Run = {
  id: number;
  mode: "warehouse_only" | "province_detail";
  created_at: string;
  parameters?: { replay_of?: number; replay_result?: "matched" | "different" };
};
type Detail = {
  kind: string;
  hospital_rows: number[];
  province_rows: number[];
  fields: string[];
  field_count: number;
  field_errors: { side: string; row: number; field: string; code: string }[];
  field_error_count: number;
};
type Page<T> = { items: T[]; has_more: boolean };

const props = defineProps<{ submissionId: number }>();
const base = "/integration/standard-submissions/" + props.submissionId + "/matches";
const busy = ref(false);
const error = ref("");
const requirements = ref<Requirements>();
const file = ref<File>();
const runs = ref<Run[]>([]);
const runOffset = ref(0);
const moreRuns = ref(false);
const openId = ref<number>();
const selectedRun = computed(() => runs.value.find((run) => run.id === openId.value));
const attributionsOpen = ref(false);
const findings = ref<Page<Detail> & { summary: Summary }>();
const findingOffset = ref(0);
const findingKind = ref("");
let pending: { checksum: string; key: string } | undefined;

const kinds: Record<string, string> = {
  matched: "匹配一致",
  field_difference: "字段差异",
  key_conflict: "主键冲突",
  split_candidate: "疑似拆分",
  merge_candidate: "疑似合并",
  unmatchable: "无法匹配",
  hospital_only: "仅院端",
  province_only: "仅省端",
};
const errors: Record<string, string> = {
  required: "缺少必填项",
  type: "类型不符",
  length: "长度超限",
  precision: "精度超限",
  unknown_code: "代码未登记",
  retired_code: "代码已停用",
  code_outside_period: "代码超出适用期",
};

async function perform(message: string, task: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await task();
  } catch {
    error.value = message;
  } finally {
    busy.value = false;
  }
}

async function readRuns(offset: number) {
  const page = await api<Page<Run>>(base, { params: { offset } });
  runs.value = page.items;
  moreRuns.value = page.has_more;
  runOffset.value = offset;
}

function reload() {
  return perform("核对范围或历史记录加载失败。", async () => {
    requirements.value = await api<Requirements>(base + "/requirements");
    await readRuns(0);
  });
}

function browse(offset: number) {
  return perform("核对运行加载失败。", () => readRuns(offset));
}

async function readFindings(offset: number) {
  findings.value = await api<Page<Detail> & { summary: Summary }>(
    base + "/" + openId.value + "/findings",
    { params: { offset, kind: findingKind.value || undefined } }
  );
  findingOffset.value = offset;
}

function find(offset: number) {
  return perform("差异明细加载失败。", () => readFindings(offset));
}

function open() {
  findings.value = undefined;
  findingKind.value = "";
  return find(0);
}

function label(run: Run) {
  const time = new Date(run.created_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
  return (
    "#" +
    run.id +
    " · " +
    (run.parameters?.replay_of
      ? "省端核对复现"
      : run.mode === "warehouse_only"
        ? "院端快照核验"
        : "院省明细核对") +
    " · " +
    time
  );
}

function pick(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0];
}

const rows = ref<Record<string, string | number | boolean | null>[]>([]),
  sourceRef = ref(""),
  purpose = ref(""),
  groupFields = ref<string[]>([]);
function submitRows() {
  const r = requirements.value;
  if (!r?.receipt) return;
  const body = {
    mode: "province_detail",
    ...r.alignment,
    receipt_id: r.receipt.id,
    receipt_sha256: r.receipt.artifact_sha256,
    source_ref: sourceRef.value,
    reason: purpose.value,
    group_fields: groupFields.value,
    row_count: rows.value.length,
    rows: rows.value,
  };
  return perform("请核对凭据、字段类型和反馈范围。", async () => {
    const bytes = new TextEncoder().encode(JSON.stringify(body));
    if (bytes.byteLength > 4 * 1024 * 1024) {
      error.value = "录入明细超过 4 MiB。";
      return;
    }
    await submit(body, await sha256(bytes.buffer));
    rows.value = [];
    sourceRef.value = purpose.value = "";
    groupFields.value = [];
  });
}
function templateFile() {
  const current = requirements.value;
  if (!current?.receipt) return;
  const data = {
    mode: "province_detail",
    ...current.alignment,
    receipt_id: current.receipt.id,
    receipt_sha256: current.receipt.artifact_sha256,
    source_ref: "",
    reason: "",
    group_fields: [],
    row_count: 0,
    rows: [],
  };
  const href = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" })
  );
  const link = document.createElement("a");
  link.href = href;
  link.download = "submission-" + props.submissionId + "-detail-template.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 30_000);
}

async function submit(data: object | File, checksum: string, replayOf?: number) {
  if (pending?.checksum !== checksum) pending = { checksum, key: newKey() };
  const row = await api<Run>(base, {
    method: "post",
    data,
    params: replayOf ? { replay_of: replayOf } : undefined,
    headers: { "Idempotency-Key": pending.key, "Content-Type": "application/json" },
    timeout: 45_000,
  });
  openId.value = row.id;
  findingKind.value = "";
  await readFindings(0);
  await readRuns(0);
  pending = undefined;
}

async function warehouseOnly() {
  const reason = await actionReason("核验院端快照", "填写核验用途", 250);
  if (reason)
    return perform("院端快照核验未完成。", () =>
      submit({ mode: "warehouse_only", reason }, reason)
    );
}

function upload(replayOf?: number) {
  const selected = file.value;
  if (!selected) return;
  const message = replayOf
    ? "历史复现未完成，请确认已选择原核对明细、分组与回执对应的文件。"
    : "匹配未完成，请核对回执、数据范围、字段标识及文件行数。";
  return perform(message, async () => {
    if (!selected.size || selected.size > 4 * 1024 * 1024) {
      error.value = "明细文件大小须在 1 字节至 4 MiB 之间。";
      return;
    }
    const digest = await sha256(await selected.arrayBuffer());
    await submit(selected, JSON.stringify([replayOf, digest]), replayOf);
  });
}

onMounted(reload);
</script>

<style scoped>
.matches-panel {
  display: grid;
  gap: 12px;
}

.match-actions,
.match-totals {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  align-items: center;
}

.match-actions :deep(.el-select) {
  min-width: min(100%, 300px);
}

.match-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.match-totals {
  padding-inline-start: 20px;
}
</style>
