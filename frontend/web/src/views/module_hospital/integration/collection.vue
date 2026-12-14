<template>
  <section v-loading="busy" class="workspace">
    <div class="bar">
      <h2>采集与水位</h2>
      <ElButton @click="refresh">刷新台账</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <details>
      <summary>登记水位流或提交独立任务</summary>
      <ElForm label-position="top" :disabled="busy" @submit.prevent="create">
        <ElRadioGroup v-model="mode"
          ><ElRadioButton value="stream">登记水位流</ElRadioButton
          ><ElRadioButton value="full">全量采集</ElRadioButton
          ><ElRadioButton value="interval">独立区间采集</ElRadioButton></ElRadioGroup
        >
        <p>仅填写获批接口及白名单模板。独立任务不会推进水位。</p>
        <div class="grid">
          <ElFormItem label="接口编号"
            ><ElInputNumber v-model="source" :min="1" :precision="0"
          /></ElFormItem>
          <ElFormItem label="模板编号"><ElInput v-model.trim="template" /></ElFormItem>
          <ElFormItem label="字段名（逗号分隔）"><ElInput v-model.trim="fields" /></ElFormItem>
          <template v-if="mode !== 'full'">
            <ElFormItem label="起点时间（含时区）"
              ><ElInput v-model.trim="lower.time" placeholder="2026-11-01T00:00:00+08:00"
            /></ElFormItem>
            <ElFormItem label="起点事件号"><ElInput v-model.trim="lower.id" /></ElFormItem>
            <ElFormItem v-if="mode === 'stream'" label="起点凭据编号"
              ><ElInput v-model.trim="baselineEvidence"
            /></ElFormItem>
            <template v-else>
              <ElFormItem label="上界时间（含时区）"
                ><ElInput v-model.trim="end.time"
              /></ElFormItem>
              <ElFormItem label="上界事件号"><ElInput v-model.trim="end.id" /></ElFormItem>
            </template>
          </template>
        </div>
        <ElButton type="primary" native-type="submit">{{
          mode === "stream" ? "登记水位流" : "提交独立任务"
        }}</ElButton>
      </ElForm>
    </details>
    <h3>水位流</h3>
    <ElTable :data="streams" empty-text="暂无水位流">
      <ElTableColumn label="水位流 / 接口" min-width="140"
        ><template #default="{ row }"
          >#{{ row.id }} / #{{ row.interface_id }} · {{ row.template }}
          {{ row.template_version }}</template
        ></ElTableColumn
      >
      <ElTableColumn label="已提交水位" min-width="225"
        ><template #default="{ row }">{{ cursorText(row.watermark) }}</template></ElTableColumn
      >
      <ElTableColumn width="106"
        ><template #default="{ row }"
          ><ElButton link type="primary" @click="choose(row)">查看批次</ElButton></template
        ></ElTableColumn
      >
    </ElTable>
    <LedgerPages
      :more="streamMore"
      :offset="streamOffset"
      :busy="busy"
      @page="(p) => perform(() => loadStreams(streamPath, p))"
    />
    <section v-if="selected">
      <h3>水位流 #{{ selected.id }} · {{ selected.template }}</h3>
      <p>源版本 {{ selected.source_revision }} · {{ selected.fields.join("、") }}</p>
      <p>起点 {{ cursorText(selected.baseline) }} · 凭据 {{ selected.baseline_evidence }}</p>
      <p>
        当前下界 {{ cursorText(selected.watermark) }}。不含下界，包含上界。请确认源端已封闭本区间。
      </p>
      <ElForm label-position="top" :disabled="busy" @submit.prevent="batch">
        <div class="grid">
          <ElFormItem label="上界时间（含时区）"
            ><ElInput v-model.trim="upper.time" placeholder="2026-11-01T00:01:00Z"
          /></ElFormItem>
          <ElFormItem label="上界事件号"><ElInput v-model.trim="upper.id" /></ElFormItem>
          <ElFormItem label="上界凭据编号"><ElInput v-model.trim="evidence" /></ElFormItem>
        </div>
        <ElButton native-type="submit" type="primary">提交增量批次</ElButton>
      </ElForm>
      <p v-if="!batches.length">暂无批次</p>
      <article v-for="b in batches" :key="b.id">
        <strong
          >批次 #{{ b.id }} · 运行 #{{ b.run_id }} · {{ label(b.status) }} ·
          {{ label(b.disposition) }}</strong
        >
        <p>{{ cursorText(b.lower) }} → {{ cursorText(b.upper) }} · 凭据 {{ b.upper_evidence }}</p>
        <p>
          源端 {{ b.source_count ?? "—" }} / 暂存 {{ b.row_count ?? "—" }} / 上限
          {{ b.row_limit }} · {{ b.request_key }}
        </p>
        <p v-if="b.diagnostic">诊断 {{ b.diagnostic }}</p>
        <p v-if="b.snapshot_ref">暂存引用 {{ b.snapshot_ref }}</p>
        <p v-if="b.replay_of_id">重跑原批次 #{{ b.replay_of_id }} · {{ b.replay_reason }}</p>
        <p v-if="b.reconciliation">
          对账 {{ label(b.reconciliation.outcome) }}
          <span v-if="b.reconciliation.baseline_batch_id">
            · 基准 #{{ b.reconciliation.baseline_batch_id }}</span
          >
          <span v-if="b.reconciliation.added != null">
            · 新增 {{ b.reconciliation.added }} · 缺失 {{ b.reconciliation.missing }} · 变化
            {{ b.reconciliation.changed }}</span
          >
        </p>
        <ElButton v-if="active(b.status)" @click="sync(b.run_id)">同步运行</ElButton>
        <ElButton
          v-if="b.replay_of_id && b.disposition === 'open' && b.status === 'succeeded'"
          @click="reconcile(b)"
          >执行暂存对账</ElButton
        >
        <ElButton
          v-if="quality && b.disposition === 'committed'"
          @click="$emit('inspect', selected.id, b.id)"
          >进入质控</ElButton
        >
        <div v-if="!b.replay_of_id && b.disposition !== 'open'" class="bar">
          <ElInput v-model="reasons[b.id]" placeholder="重跑原因（不含患者信息）" maxlength="600" />
          <ElButton :disabled="!reasons[b.id]?.trim()" @click="replay(b)">按原区间重跑</ElButton>
        </div>
      </article>
      <LedgerPages
        :more="batchMore"
        :offset="batchOffset"
        :busy="busy"
        @page="(p) => perform(() => loadBatches(batchPath(), p))"
      />
    </section>
    <h3>采集运行</h3>
    <p v-if="!runs.length">暂无运行</p>
    <article v-for="r in runs" :key="r.id">
      <div class="bar">
        <strong>#{{ r.id }} · {{ r.request.template }} · {{ label(r.status) }}</strong>
        <template v-if="active(r.status)">
          <ElButton @click="sync(r.id)">同步状态</ElButton>
          <ElPopconfirm
            v-if="r.status !== 'canceling'"
            title="确认向引擎发送取消请求？"
            @confirm="sync(r.id, true)"
            ><template #reference
              ><ElButton type="danger" plain>取消运行</ElButton></template
            ></ElPopconfirm
          >
        </template>
      </div>
      <p>
        接口 #{{ r.interface_id }} ·
        {{ r.collection_batch_id ? "批次 #" + r.collection_batch_id : "独立任务" }} ·
        {{ r.row_count ?? "—" }} / {{ r.row_limit }} 行 · {{ r.created_at }}
      </p>
      <p v-if="r.diagnostic">诊断 {{ r.diagnostic }}</p>
      <details>
        <summary>查看请求与结果</summary>
        <p>请求 {{ r.request_key }} · 日志 {{ r.log_ref }} · 模板版本 {{ r.template_version }}</p>
        <p>{{ r.request.fields.join("、") }}</p>
        <p v-if="r.request.lower">
          {{ cursorText(r.request.lower) }} → {{ cursorText(r.request.upper) }}
        </p>
        <p v-if="r.snapshot_ref">暂存引用 {{ r.snapshot_ref }}</p>
      </details>
    </article>
    <LedgerPages
      :more="runMore"
      :offset="runOffset"
      :busy="busy"
      @page="(p) => perform(() => loadRuns(runPath, p))"
    />
  </section>
</template>
<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { api } from "../archive/intake";
import { ledger, operations, FormIssue } from "./ledger";
import LedgerPages from "./ledger-pages.vue";
defineProps<{ quality: boolean }>();
defineEmits<{ inspect: [stream: number, batch: number] }>();
type Cursor = { changed_at: string; event_id: number | string };
type Stream = {
  id: number;
  interface_id: number;
  source_revision: number;
  template: string;
  template_version: string;
  fields: string[];
  baseline: Cursor;
  baseline_evidence: string;
  watermark: Cursor;
};
type Job = {
  status: string;
  row_count: number | null;
  row_limit: number;
  request_key: string;
  diagnostic?: string;
  snapshot_ref?: string;
};
type Batch = Job & {
  id: number;
  run_id: number;
  disposition: string;
  upper: Cursor;
  lower: Cursor;
  upper_evidence: string;
  source_count: number | null;
  replay_of_id?: number;
  replay_reason?: string;
  reconciliation?: {
    outcome: string;
    baseline_batch_id?: number;
    added?: number;
    missing?: number;
    changed?: number;
  };
};
type Run = Job & {
  id: number;
  interface_id: number;
  created_at: string;
  collection_batch_id?: number;
  request: { template: string; fields: string[]; lower?: Cursor; upper?: Cursor };
  template_version: string;
  log_ref: string;
};
const names: Record<string, string> = {
  submitting: "提交中",
  pending: "排队中",
  running: "运行中",
  unknown: "待引擎确认",
  canceling: "取消中",
  canceled: "已取消",
  failed: "失败",
  succeeded: "成功",
  committed: "水位已提交",
  open: "待确认",
  verified: "已对账",
  count_mismatch: "读写数量不一致",
  read_limit: "触及上限，请缩小区间",
  superseded: "区间已被后续批次覆盖",
  matched: "一致",
  different: "存在差异",
  recovered: "恢复成功",
  invalid_snapshot: "快照异常",
};
const label = (value: string) => names[value] ?? value;
const active = (status: string) =>
  ["submitting", "pending", "running", "unknown", "canceling"].includes(status);
const cursorText = (c?: Cursor) => (c ? c.changed_at + " / 事件 " + c.event_id : "—");
const { busy, error, message, perform, submit } = operations();
const streamPath = "/integration/collection-streams",
  runPath = "/integration/collector-runs";
const {
  items: streams,
  offset: streamOffset,
  more: streamMore,
  load: loadStreams,
} = ledger<Stream>();
const { items: runs, offset: runOffset, more: runMore, load: loadRuns } = ledger<Run>();
const { items: batches, offset: batchOffset, more: batchMore, load: loadBatches } = ledger<Batch>();
const selected = ref<Stream>();
const mode = ref("stream"),
  source = ref<number>(),
  template = ref(""),
  fields = ref(""),
  baselineEvidence = ref(""),
  evidence = ref("");
const lower = reactive({ time: "", id: "" }),
  end = reactive({ time: "", id: "" }),
  upper = reactive({ time: "", id: "" });
const reasons = reactive<Record<number, string>>({});
function cursor(c: typeof lower) {
  if (
    !/^\d+$/.test(c.id) ||
    !/(Z|[+-]\d\d:\d\d)$/i.test(c.time) ||
    !Number.isFinite(Date.parse(c.time))
  )
    throw new FormIssue("请填写含时区的时间和非负整数事件号。");
  return { changed_at: c.time, event_id: c.id };
}
function batchPath() {
  return streamPath + "/" + selected.value!.id + "/batches";
}
async function reload(reset = false) {
  await loadStreams(streamPath, streamOffset.value);
  await loadRuns(runPath, reset ? 0 : runOffset.value);
  if (selected.value) {
    selected.value = await api<Stream>(streamPath + "/" + selected.value.id);
    await loadBatches(batchPath(), reset ? 0 : batchOffset.value);
  }
}
function refresh() {
  return perform(() => reload());
}
function selectStream(row: Stream) {
  selected.value = row;
  batches.value = [];
  batchOffset.value = 0;
  batchMore.value = false;
  upper.time = upper.id = evidence.value = "";
}
function choose(row: Stream) {
  return perform(async () => {
    selectStream(row);
    await loadBatches(batchPath());
  });
}
function create() {
  return perform(async () => {
    const list = fields.value.split(/[,，\s]+/).filter(Boolean);
    if (!source.value || !template.value || !list.length || new Set(list).size !== list.length)
      throw new FormIssue("请填写接口编号、模板和不重复的字段名。");
    const base = { interface_id: source.value, template: template.value, fields: list };
    if (mode.value === "stream") {
      if (!baselineEvidence.value) throw new FormIssue("请填写起点凭据编号。");
      const stream = await api<Stream>(streamPath, {
        method: "post",
        data: { ...base, baseline: cursor(lower), baseline_evidence: baselineEvidence.value },
      });
      selectStream(stream);
      streamOffset.value = 0;
      message.value = "已登记水位流 #" + stream.id;
    } else {
      const run = await submit<Run>(
        runPath,
        mode.value === "full" ? base : { ...base, lower: cursor(lower), upper: cursor(end) }
      );
      message.value = "运行 #" + run.id + " · " + label(run.status);
    }
    await reload(true);
  });
}
function batch() {
  return perform(async () => {
    if (!evidence.value) throw new FormIssue("请填写上界凭据编号。");
    const result = await submit<Batch>(batchPath(), {
      upper: cursor(upper),
      upper_evidence: evidence.value,
    });
    message.value = "批次 #" + result.id + " · " + label(result.status);
    upper.time = upper.id = evidence.value = "";
    await reload(true);
  });
}
function sync(id: number, cancel = false) {
  return perform(async () => {
    const run = await api<Run>(runPath + "/" + id + (cancel ? "/cancel" : "/sync"), {
      method: "post",
      timeout: 90000,
    });
    message.value = "运行 #" + id + " · " + label(run.status);
    await reload();
  });
}
function replay(b: Batch) {
  return perform(async () => {
    const result = await submit<Batch>(batchPath() + "/" + b.id + "/replays", {
      reason: reasons[b.id]?.trim(),
    });
    message.value = "重跑批次 #" + result.id + " · " + label(result.status);
    delete reasons[b.id];
    await reload(true);
  });
}
function reconcile(b: Batch) {
  return perform(async () => {
    const result = await api<Batch>(batchPath() + "/" + b.id + "/reconcile", {
      method: "post",
      timeout: 90000,
    });
    message.value = "对账结果 · " + label(result.reconciliation?.outcome ?? result.disposition);
    await reload();
  });
}
onMounted(refresh);
</script>
<style scoped>
.workspace {
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  align-items: center;
}
.bar .el-input {
  flex: 1;
  min-width: 200px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  gap: 0 16px;
}
article,
details {
  padding: 14px 0;
  border-top: 1px solid var(--el-border-color);
}
summary {
  cursor: pointer;
}
[role="alert"] {
  color: var(--el-color-danger);
}
</style>
