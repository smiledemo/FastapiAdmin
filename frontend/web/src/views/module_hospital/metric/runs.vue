<template>
  <section v-loading="loading">
    <div class="actions">
      <ElButton v-if="selected" @click="back">运行列表</ElButton>
      <ElButton :disabled="busy" @click="refresh">刷新</ElButton>
      <ElButton type="primary" :disabled="busy" @click="start">新建快照计算</ElButton>
      <ElButton :disabled="busy" @click="compareOpen = true">运行对照</ElButton>
    </div>
    <p v-if="failed" role="alert">运行记录加载失败，请刷新重试。</p>
    <template v-else-if="selected && run">
      <h3>运行 #{{ run.id }} · {{ statuses[run.status] }}</h3>
      <p>{{ run.reason }}</p>
      <p v-if="run.is_backcast">
        新口径回算 · 来源为第 {{ run.source_version_number }} 版口径的快照
      </p>
      <p>
        来源批次 #{{ run.batch_id }} · 修订 {{ run.source_revision }} · 口径第
        {{ run.version_number }} 版
      </p>
      <p>
        {{ run.parameters.starts_on }} 至 {{ run.parameters.ends_on }} · 数据截止
        {{ run.parameters.cutoff }}
      </p>
      <p>
        快照 #{{ run.snapshot_id }} · {{ run.row_count }} 条汇总分工 ·
        {{ dateTime(run.captured_at) }}
      </p>
      <p v-if="run.started_at">
        开始 {{ dateTime(run.started_at)
        }}<span v-if="run.finished_at"> · 结束 {{ dateTime(run.finished_at) }}</span>
      </p>
      <p v-if="run.error_code" role="alert">{{ errors[run.error_code] || "计算失败" }}</p>
      <p v-if="run.result?.suppressed">运行数值受授权范围或小样本规则保护。</p>
      <p v-else-if="run.result">
        <strong>运行结果 {{ run.result.value ?? "无结果" }} {{ run.result.unit }}</strong>
        <span v-if="run.result.denominator !== null">
          · {{ run.result.numerator }} / {{ run.result.denominator }}</span
        >
      </p>
      <p v-if="run.reproducible != null" role="status">
        {{ run.reproducible ? "复算结果与原运行一致" : "复算结果与原运行存在差异" }}
      </p>
      <div class="actions">
        <ElButton v-if="run.replay_of" link @click="open(run.replay_of)"
          >查看原运行 #{{ run.replay_of }}</ElButton
        >
        <ElButton v-if="finished(run)" :disabled="busy" @click="replay">按原快照复算</ElButton>
        <ElButton
          v-if="
            run.status === 'succeeded' &&
            activeVersionId &&
            activeVersionId !== run.version_id &&
            activeVersionId !== run.source_version_id
          "
          :disabled="busy"
          @click="backcast"
          >按当前口径回算</ElButton
        >
      </div>
      <details>
        <summary>计算依据与运行环境</summary>
        <dl>
          <dt>执行规则</dt>
          <dd>{{ run.rule_engine }}</dd>
          <dt>口径说明</dt>
          <dd>
            {{ run.rule.formula.numerator
            }}<span v-if="run.rule.formula.denominator"> / {{ run.rule.formula.denominator }}</span>
          </dd>
          <dt>统计周期和时区</dt>
          <dd>{{ periods[run.parameters.period] }} · {{ run.parameters.timezone }}</dd>
          <dt>来源审核时间</dt>
          <dd>{{ dateTime(run.source_reviewed_at) }}</dd>
          <dt>历史组织映射</dt>
          <dd>{{ run.mapping_note || "按来源批次的组织归属" }}</dd>
          <dt>组织映射校验值</dt>
          <dd>
            <code>{{ run.mapping_sha256 }}</code>
          </dd>
          <dt>快照校验值</dt>
          <dd>
            <code>{{ run.snapshot_sha256 }}</code>
          </dd>
          <template v-if="run.environment">
            <dt>计算环境</dt>
            <dd>
              Python {{ run.environment.python }} · SQLite {{ run.environment.sqlite }} · SQLGlot
              {{ run.environment.sqlglot }}
            </dd>
            <dt>计算限制</dt>
            <dd>{{ run.environment.row_limit }} 行 · {{ run.environment.timeout_seconds }} 秒</dd>
            <dt>查询校验值</dt>
            <dd>
              <code>{{ run.environment.query_sha256 }}</code>
            </dd>
          </template>
        </dl>
      </details>
    </template>
    <template v-else-if="!selected">
      <p v-if="!items.length && !loading">暂无快照运行。</p>
      <ul>
        <li v-for="entry in items" :key="entry.id">
          <ElButton link type="primary" @click="open(entry.id)"
            >运行 #{{ entry.id }} · {{ statuses[entry.status] }}</ElButton
          >
          <p>
            来源批次 #{{ entry.batch_id }} · 口径第 {{ entry.version_number }} 版 · 数据截止
            {{ entry.parameters.cutoff }}
          </p>
        </li>
      </ul>
      <div v-if="offset || more" class="actions">
        <ElButton :disabled="!offset" @click="load(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!more" @click="load(offset + 50)">下一页</ElButton>
      </div>
    </template>
    <ElDialog
      v-model="compareOpen"
      title="运行对照"
      width="min(94vw, 800px)"
      append-to-body
      destroy-on-close
    >
      <RunCompare
        v-if="compareOpen"
        :path="path"
        :base-id="run?.status === 'succeeded' ? run.id : undefined"
      />
    </ElDialog>
    <ElDialog
      v-model="startOpen"
      title="新建快照计算"
      width="min(94vw, 620px)"
      append-to-body
      destroy-on-close
    >
      <ElForm label-position="top" :disabled="busy" @submit.prevent="enqueue">
        <p v-if="sourceFailed" role="alert">
          来源批次加载失败。<ElButton link @click="loadSources()">重试</ElButton>
        </p>
        <p v-else-if="!sources.length && !sourceLoading">当前没有已审核的来源批次。</p>
        <ElFormItem label="已审核来源批次">
          <ElSelect v-model="source" :loading="sourceLoading" style="width: 100%">
            <ElOption
              v-for="row in sources"
              :key="row.id"
              :value="row.id"
              :label="`批次 #${row.id} · 截止 ${row.cutoff}${row.previous_id ? ' · 补正' : ''}`"
            />
          </ElSelect>
          <ElButton v-if="moreSources" link @click="loadSources(true)">加载更多批次</ElButton>
        </ElFormItem>
        <ElFormItem label="运行说明"
          ><ElInput v-model.trim="reason" type="textarea" maxlength="600"
        /></ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="!source || !reason" :loading="busy"
          >排队计算</ElButton
        >
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import { periods, type Formula, type Page } from "./types";
import RunCompare from "./run-compare.vue";

type Basis = { id: number; previous_id: number | null; cutoff: string };
type Status = "queued" | "running" | "succeeded" | "failed";
type Run = {
  id: number;
  status: Status;
  reason: string;
  batch_id: number;
  replay_of: number | null;
  snapshot_id: number;
  captured_at: string;
  parameters: {
    period: keyof typeof periods;
    starts_on: string;
    ends_on: string;
    cutoff: string;
    timezone: string;
  };
  version_number: number;
  version_id: number;
  source_version_id: number;
  source_version_number: number;
  is_backcast: boolean;
  started_at: string | null;
  finished_at: string | null;
  rule_engine: string;
  error_code: string | null;
  mapping_sha256: string;
  snapshot_sha256: string;
  result: {
    numerator: number | null;
    denominator: number | null;
    value: string | null;
    unit: string;
    suppressed?: boolean;
  } | null;
  environment: {
    python: string;
    sqlite: string;
    sqlglot: string;
    row_limit: number;
    timeout_seconds: number;
    query_sha256: string;
  } | null;
};
type RunDetail = Run & {
  rule: { formula: Formula };
  row_count: number;
  mapping_note: string;
  source_revision: number;
  source_reviewed_at: string | null;
  reproducible: boolean | null;
};

const statuses: Record<Status, string> = {
  queued: "排队中",
  running: "计算中",
  succeeded: "已完成",
  failed: "失败",
};
const errors: Record<string, string> = {
  access_changed: "发起人权限已变化，计算未完成。",
  worker_interrupted: "任务多次中断，可以按原快照复算。",
  snapshot_missing: "来源快照不可用。",
  snapshot_mismatch: "来源快照校验失败。",
  snapshot_invalid: "快照数据与固定参数不一致。",
  rule_mismatch: "回算口径校验失败。",
  row_limit: "快照超过行数限制。",
  zero_denominator: "当前口径不允许零分母。",
  timeout: "计算超时。",
  engine_unavailable: "原计算规则执行版本不可用。",
  calculation_failed: "计算失败，可按原快照复算。",
};
const props = defineProps<{ definitionId: number; activeVersionId?: number }>();
const path = "/metrics/" + props.definitionId + "/runs";
const items = ref<Run[]>([]);
const run = ref<RunDetail>();
const selected = ref<number>();
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
const busy = ref(false);
const startOpen = ref(false);
const compareOpen = ref(false);
const sources = ref<Basis[]>([]);
const source = ref<number>();
const moreSources = ref(false);
const sourceLoading = ref(false);
const sourceFailed = ref(false);
const reason = ref("");
let request = 0;
let refreshing = false;
let timer: ReturnType<typeof setInterval> | undefined;
let fingerprint = "";
let key = newKey();

function dateTime(value: string | null) {
  return value ? new Date(value).toLocaleString() : "—";
}

function finished(item: Run) {
  return item.status === "failed" || item.status === "succeeded";
}

async function load(start = 0, quiet = false) {
  const current = ++request;
  refreshing = true;
  loading.value = !quiet;
  failed.value = false;
  try {
    const page = await api<Page<Run>>(path, { params: { offset: start } });
    if (current !== request) return;
    items.value = page.items;
    offset.value = start;
    more.value = page.has_more;
  } catch {
    if (current === request) failed.value = true;
  } finally {
    if (current === request) {
      refreshing = false;
      loading.value = false;
    }
  }
}

async function open(id: number, quiet = false) {
  const current = ++request;
  refreshing = true;
  if (id !== selected.value) run.value = undefined;
  selected.value = id;
  loading.value = !quiet;
  failed.value = false;
  try {
    const result = await api<RunDetail>(path + "/" + id);
    if (current === request) run.value = result;
  } catch {
    if (current === request) failed.value = true;
  } finally {
    if (current === request) {
      refreshing = false;
      loading.value = false;
    }
  }
}

function back() {
  selected.value = undefined;
  void load(offset.value);
}

function refresh() {
  if (selected.value) void open(selected.value);
  else void load(offset.value);
}

async function loadSources(append = false) {
  if (sourceLoading.value) return;
  sourceLoading.value = true;
  sourceFailed.value = false;
  try {
    const page = await api<Page<Basis>>(path + "/sources", {
      params: { offset: append ? sources.value.length : 0 },
    });
    sources.value = append ? sources.value.concat(page.items) : page.items;
    moreSources.value = page.has_more;
  } catch {
    sourceFailed.value = true;
  } finally {
    sourceLoading.value = false;
  }
}

function start() {
  startOpen.value = true;
  void loadSources();
}

async function submit(endpoint: string, data: object) {
  if (busy.value) return;
  const next = endpoint + JSON.stringify(data);
  if (fingerprint !== next) key = newKey();
  fingerprint = next;
  busy.value = true;
  try {
    const queued = await api<Run>(endpoint, {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    fingerprint = "";
    startOpen.value = false;
    reason.value = "";
    await open(queued.id);
  } catch {
    // Keep the request identity when retrying an interrupted submit.
  } finally {
    busy.value = false;
  }
}

async function enqueue() {
  if (source.value && reason.value)
    await submit(path, { batch_id: source.value, reason: reason.value });
}

async function replay() {
  const current = run.value;
  if (!current || !finished(current)) return;
  const note = await actionReason("按原快照复算", "记录本次复算目的", 600);
  if (note && current.id === selected.value)
    await submit(path + "/" + current.id + "/replay", { reason: note });
}
async function backcast() {
  const current = run.value;
  if (!current || current.status !== "succeeded" || !props.activeVersionId) return;
  const version = props.activeVersionId;
  const note = await actionReason("按当前口径回算", "填写回算目的，沿用本运行的固定快照", 600);
  if (note && current.id === selected.value)
    await submit(path + "/" + current.id + "/backcast", { reason: note, version_id: version });
}
onMounted(() => {
  void load();
  timer = setInterval(() => {
    if (refreshing || failed.value || busy.value || startOpen.value) return;
    if (selected.value && run.value && !finished(run.value)) void open(selected.value, true);
    else if (!selected.value && items.value.some((item) => !finished(item)))
      void load(offset.value, true);
  }, 3500);
});
onBeforeUnmount(() => clearInterval(timer));
</script>

<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin: 0.35rem 0;
}
.actions :deep(.el-button) {
  margin: 0;
}
ul {
  list-style: none;
  padding: 0;
}
li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.45rem 0;
}
p,
dd {
  overflow-wrap: anywhere;
}
dl {
  display: grid;
  gap: 0.35rem;
}
dt {
  font-weight: 600;
}
dd {
  margin: 0 0 0.45rem;
}
</style>
