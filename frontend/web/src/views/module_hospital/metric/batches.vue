<template>
  <section v-loading="loading">
    <div class="actions">
      <ElButton v-if="canCollect && versionId" type="primary" @click="createOpen = true"
        >新建填报批次</ElButton
      >
      <ElButton v-if="selected" @click="back">批次列表</ElButton>
      <ElButton @click="refresh">刷新</ElButton>
    </div>
    <p v-if="failed" role="alert">加载失败，请刷新重试。</p>
    <template v-else-if="!selected">
      <p v-if="!items.length && !loading">暂无可查看的填报批次。</p>
      <ul class="rows">
        <li v-for="row in items" :key="row.id">
          <ElButton link type="primary" @click="open(row.id)"
            >批次 #{{ row.id }} · {{ row.starts_on }} 至 {{ row.ends_on }}</ElButton
          >
          <p>
            {{ batchStatuses[row.status] }} · 截止 {{ row.cutoff
            }}<span v-if="row.previous_id"> · 补正 #{{ row.previous_id }}</span>
            <span v-if="row.sealed_at"> · 已封账</span>
            <span v-if="row.revision_kind === 'late'"> · 迟到补报</span>
          </p>
        </li>
      </ul>
      <div v-if="offset || more" class="actions">
        <ElButton :disabled="!offset" @click="list(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!more" @click="list(offset + 50)">下一页</ElButton>
      </div>
    </template>
    <template v-else-if="detail">
      <h3>批次 #{{ detail.id }} · {{ batchStatuses[detail.status] }}</h3>
      <p>
        {{ detail.starts_on }} 至 {{ detail.ends_on }} · 数据截止 {{ detail.cutoff }} · 口径版本 #{{
          detail.version_id
        }}
      </p>
      <p>{{ detail.reason }}</p>
      <p v-if="detail.sealed_at">
        已封账 · {{ new Date(detail.sealed_at).toLocaleString() }} · 绑定运行 #{{
          detail.sealed_run_id
        }}
      </p>
      <div class="actions">
        <ElButton v-if="detail.previous_id" link @click="open(detail.previous_id)"
          >查看补正前批次</ElButton
        >
        <ElButton v-if="detail.successor_id" link @click="open(detail.successor_id)"
          >查看后续补正</ElButton
        >
        <ElButton v-if="detail.can_seal" :disabled="busy" @click="openClose('seal')">封账</ElButton>
        <ElButton v-if="detail.can_correct" :disabled="busy" @click="correct">{{
          detail.sealed_at ? "发起封账修订" : "发起补正"
        }}</ElButton>
        <ElButton
          v-if="detail.can_correct && detail.sealed_at"
          :disabled="busy"
          @click="openClose('late')"
          >迟到补报</ElButton
        >
      </div>
      <p v-if="detail.totals">
        {{ detail.status === "approved" ? "审核汇总" : "填报汇总" }} ·
        {{ detail.totals.value ?? "无结果" }} {{ detail.totals.unit }}
        <span v-if="detail.totals.denominator !== null">
          · {{ detail.totals.numerator }} / {{ detail.totals.denominator }}</span
        >
      </p>
      <div v-if="detail.rows.some((row) => row.editable)" class="import">
        <div class="actions">
          <ElButton :disabled="busy" @click="download">下载 CSV 模板</ElButton>
          <input
            type="file"
            accept=".csv,text/csv"
            aria-label="选择 CSV 文件"
            :disabled="busy"
            @change="choose"
          />
        </div>
        <div v-if="file" class="actions">
          <ElButton :disabled="busy" @click="importFile(false)">检查文件</ElButton>
          <ElButton
            v-if="check && !check.errors.length && !check.committed"
            type="primary"
            :disabled="busy"
            @click="importFile(true)"
            >确认导入</ElButton
          >
        </div>
        <p v-if="check">
          {{ check.committed ? "已导入" : "检查通过" }} {{ check.accepted }} 行<span
            v-if="check.errors.length"
            >，有 {{ check.errors.length }} 项错误，批次未修改</span
          >
        </p>
        <ul v-if="check?.errors.length" role="alert">
          <li v-for="(issue, index) in check.errors" :key="index">
            {{ issue.line ? "第 " + issue.line + " 行 · " : "" }}{{ issue.message }}
          </li>
        </ul>
      </div>
      <ul class="rows">
        <li v-for="row in detail.rows" :key="row.id">
          <strong>{{
            [row.organisation.campus, row.organisation.department].filter(Boolean).join(" · ") ||
            "全院"
          }}</strong>
          <p>
            {{ row.organisation.assignee }} · {{ row.numerator ?? "待填报"
            }}<span v-if="row.denominator !== null"> / {{ row.denominator }}</span>
          </p>
          <p v-if="row.provenance">
            {{ row.provenance.source }} ·
            {{ row.provenance.mode === "csv" ? row.provenance.filename : "人工填报" }}
          </p>
          <div class="actions">
            <ElButton v-if="row.editable" link :disabled="busy" @click="edit(row)"
              >填写数据</ElButton
            >
            <ElButton v-if="detail.can_reassign" link :disabled="busy" @click="assign(row)"
              >改派</ElButton
            >
          </div>
        </li>
      </ul>
      <div class="actions">
        <ElButton
          v-for="action in detail.actions"
          :key="action"
          type="primary"
          :disabled="busy"
          @click="act(action)"
          >{{ batchActions[action] }}</ElButton
        >
        <span
          v-if="
            canCollect &&
            ['draft', 'returned'].includes(detail.status) &&
            !detail.actions.includes('submit')
          "
          >全部分工填写后可提交。</span
        >
      </div>
      <ul v-if="detail.history.length" class="rows">
        <li v-for="(event, index) in detail.history" :key="index">
          <strong
            >{{ batchActions[event.action] }} · {{ new Date(event.at).toLocaleString() }}</strong
          >
          <p>{{ event.reason }}</p>
        </li>
      </ul>
    </template>
    <ElDialog
      v-model="closeOpen"
      :title="closeMode === 'seal' ? '封账' : '迟到补报'"
      width="min(94vw, 590px)"
      append-to-body
      destroy-on-close
    >
      <BatchClose
        v-if="closeOpen && detail"
        :batch="detail"
        :path="path"
        :mode="closeMode"
        @saved="closed"
      />
    </ElDialog>
    <ElDialog
      v-model="createOpen"
      title="新建填报批次"
      width="min(94vw, 760px)"
      append-to-body
      destroy-on-close
    >
      <BatchCreate
        v-if="createOpen && versionId"
        :version-id="versionId"
        :path="path"
        @created="created"
      />
    </ElDialog>
    <ElDialog
      v-model="editOpen"
      title="填写数据"
      width="min(94vw, 520px)"
      append-to-body
      destroy-on-close
    >
      <ElForm v-if="target" label-position="top" @submit.prevent="save">
        <ElFormItem :label="detail?.formula.kind === 'ratio' ? '分子' : '计数值'"
          ><ElInput v-model.trim="numerator" inputmode="numeric" maxlength="12"
        /></ElFormItem>
        <ElFormItem v-if="detail?.formula.kind === 'ratio'" label="分母"
          ><ElInput v-model.trim="denominator" inputmode="numeric" maxlength="12"
        /></ElFormItem>
        <ElFormItem label="数据来源"
          ><ElInput v-model.trim="source" type="textarea" maxlength="600"
        /></ElFormItem>
        <p v-if="entryError" role="alert">{{ entryError }}</p>
        <ElButton type="primary" native-type="submit" :loading="busy">保存填报</ElButton>
      </ElForm>
    </ElDialog>
    <ElDialog
      v-model="assignOpen"
      title="改派填报人"
      width="min(94vw, 520px)"
      append-to-body
      destroy-on-close
    >
      <ElForm v-if="target" label-position="top" @submit.prevent="saveAssignee">
        <ElFormItem label="新填报人"
          ><BatchPerson v-if="assignOpen" v-model="assignee" :path="path"
        /></ElFormItem>
        <ElFormItem label="改派原因"
          ><ElInput v-model.trim="assignReason" type="textarea" maxlength="600"
        /></ElFormItem>
        <ElButton
          type="primary"
          native-type="submit"
          :disabled="!assignee || !assignReason"
          :loading="busy"
          >保存分工</ElButton
        >
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, shallowRef } from "vue";
import { request } from "@utils";
import { ElMessage } from "element-plus";
import { api, newKey } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import BatchCreate from "./batch-create.vue";
import BatchClose from "./batch-close.vue";
import BatchPerson from "./batch-person.vue";
import {
  batchActions,
  batchStatuses,
  type Batch,
  type BatchAction,
  type BatchDetail,
  type BatchRow,
  type ImportCheck,
} from "./batch-types";
import type { Page } from "./types";

const props = defineProps<{ definitionId: number; versionId?: number }>();
const path = "/metrics/" + props.definitionId + "/batches";
const items = ref<Batch[]>([]);
const detail = ref<BatchDetail>();
const selected = ref<number>();
const offset = ref(0);
const more = ref(false);
const canCollect = ref(false);
const busy = ref(false);
const loading = ref(false);
const failed = ref(false);
const createOpen = ref(false);
const closeOpen = ref(false);
const closeMode = ref<"seal" | "late">("seal");
const editOpen = ref(false);
const assignOpen = ref(false);
const target = ref<BatchRow>();
const numerator = ref("");
const denominator = ref("");
const source = ref("");
const entryError = ref("");
const assignee = ref<number>();
const assignReason = ref("");
const file = shallowRef<File>();
const check = ref<ImportCheck>();
let fileKey = newKey();
let workflowKey = newKey();
let fingerprint = "";
let generation = 0;

async function list(start: number) {
  const current = ++generation;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Batch> & { can_collect: boolean }>(path, {
      params: { offset: start },
    });
    if (current !== generation) return;
    items.value = result.items;
    canCollect.value = result.can_collect;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    if (current === generation) failed.value = true;
  } finally {
    if (current === generation) loading.value = false;
  }
}

async function open(id: number) {
  const current = ++generation;
  if (selected.value !== id) {
    detail.value = undefined;
    file.value = undefined;
    check.value = undefined;
  }
  selected.value = id;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<BatchDetail>(path + "/" + id);
    if (current === generation) detail.value = result;
  } catch {
    if (current === generation) failed.value = true;
  } finally {
    if (current === generation) loading.value = false;
  }
}

function back() {
  selected.value = undefined;
  detail.value = undefined;
  void list(offset.value);
}
function refresh() {
  if (selected.value) void open(selected.value);
  else void list(offset.value);
}
function created(id: number) {
  createOpen.value = false;
  void open(id);
}
function edit(row: BatchRow) {
  target.value = row;
  numerator.value = row.numerator == null ? "" : String(row.numerator);
  denominator.value = row.denominator == null ? "" : String(row.denominator);
  source.value = row.provenance?.source || "";
  entryError.value = "";
  editOpen.value = true;
}
function assign(row: BatchRow) {
  target.value = row;
  assignee.value = undefined;
  assignReason.value = "";
  assignOpen.value = true;
}
async function perform(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  try {
    await action();
  } catch {
    /* The request client displays the server error. */
  } finally {
    busy.value = false;
  }
}
async function save() {
  const row = target.value;
  const id = selected.value;
  if (!row || !id) return;
  const ratio = detail.value?.formula.kind === "ratio";
  if (
    !/^\d{1,12}$/.test(numerator.value) ||
    (ratio && !/^\d{1,12}$/.test(denominator.value)) ||
    !source.value
  ) {
    entryError.value = "请填写非负整数和数据来源。";
    return;
  }
  await perform(async () => {
    await api(path + "/" + id + "/rows/" + row.id, {
      method: "put",
      data: {
        numerator: Number(numerator.value),
        denominator: ratio ? Number(denominator.value) : null,
        source: source.value,
        revision: row.revision,
      },
    });
    editOpen.value = false;
    await open(id);
  });
}
async function saveAssignee() {
  const row = target.value;
  const id = selected.value;
  if (!row || !id || !assignee.value || !assignReason.value) return;
  await perform(async () => {
    await api(path + "/" + id + "/rows/" + row.id + "/assignee", {
      method: "put",
      data: { assignee_id: assignee.value, reason: assignReason.value, revision: row.revision },
    });
    assignOpen.value = false;
    await open(id);
  });
}
async function download() {
  const id = selected.value;
  if (!id) return;
  await perform(async () => {
    const { data } = await request<Blob>({
      url: "/hospital" + path + "/" + id + "/template",
      responseType: "blob",
    });
    const href = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = href;
    link.download = "metric-batch-" + id + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 30_000);
  });
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement;
  file.value = input.files?.[0];
  fileKey = newKey();
  check.value = undefined;
  if (
    file.value &&
    (!file.value.name.toLowerCase().endsWith(".csv") || file.value.size > 256 * 1024)
  ) {
    ElMessage.warning("请选择 256 KiB 以内的 UTF-8 CSV 文件");
    file.value = undefined;
    input.value = "";
  }
}
async function importFile(commit: boolean) {
  const id = selected.value;
  if (!id || !file.value) return;
  await perform(async () => {
    const result = await api<ImportCheck>(path + "/" + id + "/import" + (commit ? "" : "/check"), {
      method: "post",
      params: { filename: file.value!.name },
      data: file.value,
      headers: { "Content-Type": "text/csv", ...(commit ? { "Idempotency-Key": fileKey } : {}) },
    });
    check.value = result;
    if (result.committed) await open(id);
  });
}
async function workflow(endpoint: string, data: object) {
  const next = endpoint + JSON.stringify(data);
  if (next !== fingerprint) workflowKey = newKey();
  fingerprint = next;
  await perform(async () => {
    const result = await api<{ id: number }>(endpoint, {
      method: "post",
      data,
      headers: { "Idempotency-Key": workflowKey },
    });
    fingerprint = "";
    await open(result.id);
  });
}
async function act(action: BatchAction) {
  const batch = detail.value;
  if (!batch || busy.value) return;
  const reason = await actionReason(batchActions[action], "填写办理说明", 600);
  if (reason && selected.value === batch.id)
    await workflow(path + "/" + batch.id + "/actions", {
      action,
      reason,
      revision: batch.revision,
    });
}
async function correct() {
  const id = selected.value;
  if (!id || busy.value) return;
  const reason = await actionReason(
    detail.value?.sealed_at ? "发起封账修订" : "发起补正",
    "填写补正原因和依据",
    600
  );
  if (reason && selected.value === id) await workflow(path + "/" + id + "/correction", { reason });
}
function openClose(mode: "seal" | "late") {
  closeMode.value = mode;
  closeOpen.value = true;
}
function closed(id: number) {
  closeOpen.value = false;
  void open(id);
}
onMounted(() => void list(0));
</script>

<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  align-items: center;
}
.actions :deep(.el-button) {
  margin: 0;
}
.rows {
  padding: 0;
  list-style: none;
}
.rows li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.55rem 0;
  overflow-wrap: anywhere;
}
.rows p {
  margin: 0.35rem 0;
}
.import {
  border: 1px solid var(--el-border-color-light);
  border-radius: 0.4rem;
  padding: 0.65rem;
}
.import input {
  max-width: 100%;
}
</style>
