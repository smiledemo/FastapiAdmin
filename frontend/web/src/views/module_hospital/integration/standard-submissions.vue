<template>
  <section v-loading="busy" class="submissions">
    <div class="submission-actions">
      <h2>省标报送批次与反馈</h2>
      <ElButton :disabled="busy" @click="refresh(0)">刷新</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>

    <details v-if="page?.can_operate">
      <summary>登记报送原件</summary>
      <ElForm label-position="top" :disabled="busy" @submit.prevent="create">
        <div class="submission-grid">
          <ElFormItem label="已入库的中间库批次编号">
            <ElInputNumber v-model="warehouseId" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="报送机构编号"
            ><ElInput v-model="organisation" maxlength="120"
          /></ElFormItem>
          <ElFormItem label="正式报送通道编号"
            ><ElInput v-model="channel" maxlength="120"
          /></ElFormItem>
          <ElFormItem label="实际报送文件">
            <input type="file" :disabled="busy" @change="packageFile = chosenFile($event)" />
          </ElFormItem>
        </div>
        <ElFormItem label="报送说明"><ElInput v-model="reason" maxlength="250" /></ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="!canCreate"
          >登记并保存原件</ElButton
        >
      </ElForm>
    </details>

    <ElEmpty v-if="page && !page.items.length" description="暂无可查阅的报送批次" />
    <ElTable v-if="page?.items.length" :data="page.items">
      <ElTableColumn prop="id" label="批次" width="75" />
      <ElTableColumn prop="warehouse_id" label="中间库批次" width="110" />
      <ElTableColumn prop="channel_ref" label="报送通道" min-width="135" />
      <ElTableColumn prop="organisation_ref" label="报送机构" min-width="125" />
      <ElTableColumn label="流程状态" min-width="130">
        <template #default="{ row }">
          <span v-if="row.amendment_kind">{{ amendmentLabels[row.amendment_kind] }} · </span>
          {{ statusLabels[row.status] }}
        </template>
      </ElTableColumn>
      <ElTableColumn label="查看" width="80">
        <template #default="{ row }">
          <ElButton link type="primary" :disabled="busy" @click="open(row.id)">详情</ElButton>
        </template>
      </ElTableColumn>
    </ElTable>
    <div v-if="offset || page?.has_more" class="submission-actions">
      <ElButton :disabled="busy || !offset" @click="refresh(offset - 50)">上一页</ElButton>
      <ElButton :disabled="busy || !page?.has_more" @click="refresh(offset + 50)">下一页</ElButton>
    </div>

    <section v-if="selected" class="submission-detail">
      <h3>报送批次 #{{ selected.id }} · {{ statusLabels[selected.status] }}</h3>
      <p>
        {{ selected.organisation_ref }} · {{ selected.channel_ref
        }}<span v-if="selected.dispatch_ref"> · 省端批次 {{ selected.dispatch_ref }}</span>
      </p>
      <section
        v-if="selected.amendment_kind || selected.amendments?.length || selected.dispatch_ref"
      >
        <h4>补报与更正</h4>
        <p v-if="selected.amendment_kind">
          {{ amendmentLabels[selected.amendment_kind] }} · 证据 {{ selected.amendment_evidence }}
        </p>
        <p v-if="selected.predecessor">
          上一报送批次
          <ElButton link type="primary" :disabled="busy" @click="open(selected.predecessor.id)">
            #{{ selected.predecessor.id }}
          </ElButton>
          · {{ statusLabels[selected.predecessor.status] }}
        </p>
        <ul v-if="selected.amendments?.length">
          <li v-for="item in selected.amendments" :key="item.id">
            <ElButton link type="primary" :disabled="busy" @click="open(item.id)"
              >#{{ item.id }}</ElButton
            >
            · {{ amendmentLabels[item.amendment_kind || ""] }} · {{ statusLabels[item.status] }}
          </li>
        </ul>
        <ElButton v-if="canAmend" :disabled="busy" @click="beginAmendment">发起补报或更正</ElButton>
      </section>
      <div class="submission-grid outcomes">
        <div>
          <h4>院端中间库</h4>
          <p>批次 #{{ selected.warehouse_id }} · {{ selected.warehouse_snapshot.row_count }} 行</p>
          <p>
            {{ selected.warehouse_snapshot.business_on }} · 组合 #{{
              selected.warehouse_snapshot.bundle_id
            }}
          </p>
        </div>
        <div v-for="stage in outcomes" :key="stage.kind">
          <h4>{{ stage.label }}</h4>
          <template v-if="stage.event">
            <p>{{ statusLabels[stage.event.to_status] }} · {{ stage.event.external_ref }}</p>
            <p>{{ formatTime(stage.event.occurred_at) }}</p>
            <p v-if="stage.event.evidence.reported_rows != null">
              省端记录数 {{ stage.event.evidence.reported_rows }}
            </p>
            <ElButton
              v-if="canDownload"
              link
              type="primary"
              :disabled="busy"
              @click="download(stage.event)"
            >
              提取回执原件
            </ElButton>
          </template>
          <p v-else>暂无回执</p>
        </div>
      </div>
      <section v-if="selected.can_review && selected.dispatch_ref">
        <ElButton :disabled="busy" @click="historyOpen = !historyOpen">
          {{ historyOpen ? "收起历史复现" : "历史复现" }}
        </ElButton>
        <StandardHistory v-if="historyOpen" :key="selected.id" :batch-id="selected.id" />
      </section>

      <details>
        <summary>原件及核验摘要</summary>
        <dl>
          <dt>文件名</dt>
          <dd>{{ selected.package_name }}</dd>
          <dt>报送文件 SHA-256</dt>
          <dd>{{ selected.package_sha256 }}</dd>
          <dt>中间库输出 SHA-256</dt>
          <dd>{{ selected.warehouse_snapshot.output_sha256 }}</dd>
        </dl>
        <ElButton v-if="selected.uploaded_at && canDownload" :disabled="busy" @click="download()">
          提取报送原件
        </ElButton>
      </details>

      <ElForm
        v-if="
          selected.is_owner &&
          selected.can_operate &&
          selected.status === 'draft' &&
          !selected.uploaded_at
        "
        label-position="top"
        @submit.prevent="resume"
      >
        <ElFormItem label="补传原文件"
          ><input type="file" :disabled="busy" @change="retryFile = chosenFile($event)"
        /></ElFormItem>
        <ElButton native-type="submit" :disabled="busy || !retryFile">核验并保存</ElButton>
      </ElForm>

      <div
        v-if="selected.can_review && !selected.is_owner && selected.status === 'draft'"
        class="submission-actions"
      >
        <ElButton
          type="primary"
          :disabled="busy || !selected.uploaded_at"
          @click="decide('approve')"
          >复核通过</ElButton
        >
        <ElButton :disabled="busy" @click="decide('return')">退回</ElButton>
      </div>

      <ElForm
        v-if="selected.is_owner && selected.can_operate && selected.status === 'approved'"
        label-position="top"
        :disabled="busy"
        @submit.prevent="dispatch"
      >
        <h4>登记实际提交</h4>
        <div class="submission-grid">
          <ElFormItem label="省端批次编号"
            ><ElInput v-model="dispatchRef" maxlength="120"
          /></ElFormItem>
          <ElFormItem label="实际提交时间（北京时间）">
            <ElDatePicker
              v-model="dispatchAt"
              type="datetime"
              value-format="YYYY-MM-DD[T]HH:mm:ss"
            />
          </ElFormItem>
          <ElFormItem label="提交依据"
            ><ElInput v-model="dispatchNote" maxlength="250"
          /></ElFormItem>
        </div>
        <ElButton
          type="primary"
          native-type="submit"
          :disabled="busy || !dispatchRef.trim() || !dispatchAt || !dispatchNote.trim()"
        >
          保存提交记录
        </ElButton>
      </ElForm>

      <ElForm
        v-if="selected.can_review && receiptStage"
        label-position="top"
        :disabled="busy"
        @submit.prevent="recordReceipt"
      >
        <h4>{{ receiptStage === "acceptance" ? "登记省端接收回执" : "登记省端最终反馈" }}</h4>
        <div class="submission-grid">
          <ElFormItem label="反馈结论">
            <ElSelect v-model="outcome">
              <ElOption
                v-for="value in receiptOutcomes"
                :key="value"
                :label="statusLabels[value]"
                :value="value"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="省端回执编号"
            ><ElInput v-model="receiptRef" maxlength="120"
          /></ElFormItem>
          <ElFormItem label="反馈时间（北京时间）">
            <ElDatePicker
              v-model="receiptAt"
              type="datetime"
              value-format="YYYY-MM-DD[T]HH:mm:ss"
            />
          </ElFormItem>
          <ElFormItem label="省端记录数（可选）">
            <ElInputNumber
              v-model="reportedRows"
              :min="0"
              :max="2147483647"
              :precision="0"
              :controls="false"
            />
          </ElFormItem>
          <ElFormItem label="省端回执原文件">
            <input
              :key="selected.id + '-' + selected.revision"
              type="file"
              :disabled="busy"
              @change="receiptFile = chosenFile($event)"
            />
          </ElFormItem>
        </div>
        <ElButton
          type="primary"
          native-type="submit"
          :disabled="busy || !outcome || !receiptRef.trim() || !receiptAt || !receiptFile"
        >
          保存回执
        </ElButton>
      </ElForm>

      <details v-if="selected.history.length">
        <summary>办理记录</summary>
        <ol>
          <li v-for="event in selected.history" :key="event.id">
            {{ formatTime(event.occurred_at) }} · {{ statusLabels[event.to_status] }}
            <span v-if="event.evidence.reason"> · {{ event.evidence.reason }}</span>
          </li>
        </ol>
      </details>
      <template v-if="selected.can_review">
        <ElButton :disabled="busy" @click="matchesOpen = !matchesOpen">
          {{ matchesOpen ? "收起院省核对" : "院省明细匹配" }}
        </ElButton>
        <StandardMatches v-if="matchesOpen" :key="selected.id" :submission-id="selected.id" />
      </template>
    </section>
    <ElDialog
      :model-value="!!amendmentParent"
      title="发起补报或更正"
      width="min(720px, 94vw)"
      destroy-on-close
      :close-on-click-modal="!busy"
      :show-close="!busy"
      @close="amendmentParent = undefined"
    >
      <ElForm
        v-if="amendmentParent"
        label-position="top"
        :disabled="busy"
        @submit.prevent="saveAmendment"
      >
        <p>
          原批次 #{{ amendmentParent.id }} · {{ amendmentParent.organisation_ref }} ·
          {{ amendmentParent.channel_ref }}
        </p>
        <div class="submission-grid">
          <ElFormItem label="办理类型">
            <ElSelect v-model="amendmentKind">
              <ElOption label="补报" value="supplement" />
              <ElOption label="更正" value="correction" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="同业务范围的中间库批次编号">
            <ElInputNumber v-model="amendmentWarehouse" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="办理依据编号"
            ><ElInput v-model="amendmentEvidence" maxlength="120"
          /></ElFormItem>
          <ElFormItem label="补报或更正原件">
            <input type="file" :disabled="busy" @change="amendmentFile = chosenFile($event)" />
          </ElFormItem>
        </div>
        <ElFormItem label="办理原因"
          ><ElInput v-model="amendmentReason" maxlength="250"
        /></ElFormItem>
        <p v-if="error" role="alert">{{ error }}</p>
        <ElButton type="primary" native-type="submit" :disabled="!canSaveAmendment || busy"
          >登记新批次</ElButton
        >
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { request } from "@utils";
import { actionReason } from "../assessment/review-ui";
import { api, newKey, sha256 } from "../archive/intake";
import StandardMatches from "./standard-matches.vue";
import StandardHistory from "./standard-history.vue";

type EventRecord = {
  id: number;
  kind: string;
  to_status: string;
  occurred_at: string;
  external_ref: string | null;
  artifact_sha256: string | null;
  evidence: { reason?: string; reported_rows?: number | null; artifact_name?: string | null };
};
type Batch = {
  id: number;
  warehouse_id: number;
  organisation_ref: string;
  channel_ref: string;
  package_name: string;
  package_sha256: string;
  uploaded_at: string | null;
  status: string;
  revision: number;
  dispatch_ref: string | null;
  amendment_kind?: string | null;
  amendment_evidence?: string | null;
  warehouse_snapshot: {
    row_count: number;
    business_on: string;
    bundle_id: number;
    output_sha256: string;
  };
};
type RelatedSubmission = Pick<Batch, "id" | "status" | "dispatch_ref" | "amendment_kind">;
type Detail = Batch & {
  is_owner: boolean;
  can_operate: boolean;
  can_review: boolean;
  history: EventRecord[];
  predecessor?: RelatedSubmission | null;
  amendments?: RelatedSubmission[];
};
type BatchPage = { items: Batch[]; has_more: boolean; can_operate: boolean; can_review: boolean };

const base = "/integration/standard-submissions";
const page = ref<BatchPage>();
const offset = ref(0);
const selected = ref<Detail>();
const matchesOpen = ref(false);
const historyOpen = ref(false);
const busy = ref(false);
const error = ref("");
const warehouseId = ref<number>();
const organisation = ref("");
const channel = ref("");
const reason = ref("");
const packageFile = ref<File>();
const amendmentParent = ref<Detail>();
const amendmentKind = ref<"supplement" | "correction">("correction");
const amendmentWarehouse = ref<number>();
const amendmentEvidence = ref("");
const amendmentReason = ref("");
const amendmentFile = ref<File>();
const retryFile = ref<File>();
const dispatchRef = ref("");
const dispatchAt = ref("");
const dispatchNote = ref("");
const outcome = ref("");
const receiptRef = ref("");
const receiptAt = ref("");
const receiptFile = ref<File>();
const reportedRows = ref<number>();
const pending = new Map<string, { identity: string; key: string }>();

const statusLabels: Record<string, string> = {
  draft: "待复核",
  returned: "已退回",
  approved: "待提交",
  submitted: "已登记提交",
  accepted: "省端已接收",
  rejected: "省端拒收",
  completed: "省端处理完成",
  processing_failed: "省端处理失败",
};
const amendmentLabels: Record<string, string> = { correction: "更正", supplement: "补报" };
const canAmend = computed(
  () =>
    !!(
      selected.value?.can_operate &&
      selected.value.dispatch_ref &&
      !selected.value.amendments?.some((item) => item.dispatch_ref)
    )
);
const canSaveAmendment = computed(
  () =>
    !!(
      amendmentWarehouse.value &&
      amendmentEvidence.value.trim() &&
      amendmentReason.value.trim() &&
      amendmentFile.value
    )
);
const canCreate = computed(
  () =>
    !!(
      warehouseId.value &&
      organisation.value.trim() &&
      channel.value.trim() &&
      reason.value.trim() &&
      packageFile.value &&
      !busy.value
    )
);
const canDownload = computed(() => {
  const row = selected.value;
  return (
    row &&
    ((row.can_review && !row.is_owner) ||
      (row.can_operate && row.is_owner && !["draft", "returned"].includes(row.status)))
  );
});
const outcomes = computed(() => [
  {
    kind: "acceptance",
    label: "省端接收",
    event: selected.value?.history.find((event) => event.kind === "acceptance"),
  },
  {
    kind: "final",
    label: "省端最终结果",
    event: selected.value?.history.find((event) => event.kind === "final"),
  },
]);
const receiptStage = computed(() =>
  selected.value?.status === "submitted"
    ? "acceptance"
    : selected.value?.status === "accepted"
      ? "final"
      : undefined
);
const receiptOutcomes = computed(() =>
  receiptStage.value === "acceptance"
    ? ["accepted", "rejected"]
    : ["completed", "processing_failed"]
);
watch([() => selected.value?.id, receiptStage], () => {
  outcome.value = receiptStage.value ? receiptOutcomes.value[0] || "" : "";
  receiptRef.value = "";
  receiptAt.value = "";
  receiptFile.value = undefined;
  reportedRows.value = undefined;
});
watch(
  () => selected.value?.id,
  () => {
    matchesOpen.value = false;
    historyOpen.value = false;
    dispatchRef.value = "";
    dispatchAt.value = "";
    dispatchNote.value = "";
  }
);

function chosenFile(event: Event) {
  return (event.target as HTMLInputElement).files?.[0];
}
function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
}
function keyFor(operation: string, identity: unknown) {
  const text = JSON.stringify(identity);
  const existing = pending.get(operation);
  if (existing?.identity === text) return existing.key;
  const key = newKey();
  pending.set(operation, { identity: text, key });
  return key;
}

async function perform(message: string, task: () => Promise<void>) {
  if (busy.value) return;
  error.value = "";
  busy.value = true;
  try {
    await task();
  } catch {
    error.value = message;
  } finally {
    busy.value = false;
  }
}
async function readPage(current: number) {
  page.value = await api<BatchPage>(base, { params: { offset: current } });
  offset.value = current;
}
function refresh(current: number) {
  return perform("报送批次查询失败。", () => readPage(current));
}
async function reload(id: number) {
  selected.value = await api<Detail>(base + "/" + id);
  await readPage(0);
}
function open(id: number) {
  return perform("报送详情查询失败。", async () => {
    selected.value = await api<Detail>(base + "/" + id);
    retryFile.value = undefined;
  });
}
function upload(id: number, file: File) {
  return api(base + "/" + id + "/package", {
    method: "put",
    data: file,
    headers: { "Content-Type": "application/octet-stream" },
    timeout: 45_000,
  });
}
function create() {
  const file = packageFile.value;
  if (!canCreate.value || !file) return;
  return perform("原件登记或上传未完成，请核对文件和中间库批次后重试。", async () => {
    if (!file.size || file.size > 8 * 1024 * 1024) {
      error.value = "报送原件大小须在 1 字节至 8 MiB 之间。";
      return;
    }
    const data = {
      warehouse_id: warehouseId.value,
      organisation_ref: organisation.value.trim(),
      channel_ref: channel.value.trim(),
      package_name: file.name,
      package_sha256: await sha256(await file.arrayBuffer()),
      package_size: file.size,
      reason: reason.value.trim(),
    };
    const row = await api<Batch>(base, {
      method: "post",
      data,
      headers: { "Idempotency-Key": keyFor("create", data) },
    });
    await upload(row.id, file);
    await reload(row.id);
  });
}
function beginAmendment() {
  if (!canAmend.value || !selected.value) return;
  error.value = "";
  amendmentKind.value = "correction";
  amendmentWarehouse.value = undefined;
  amendmentEvidence.value = "";
  amendmentReason.value = "";
  amendmentFile.value = undefined;
  amendmentParent.value = selected.value;
}
function saveAmendment() {
  const parent = amendmentParent.value;
  const file = amendmentFile.value;
  if (!parent || !file || !canSaveAmendment.value) return;
  return perform("补报更正未保存，请核对原批次和新中间库的业务范围。", async () => {
    if (!file.size || file.size > 8 * 1024 * 1024) {
      error.value = "报送原件大小须在 1 字节至 8 MiB 之间。";
      return;
    }
    const data = {
      warehouse_id: amendmentWarehouse.value,
      amendment_kind: amendmentKind.value,
      amendment_evidence: amendmentEvidence.value.trim(),
      reason: amendmentReason.value.trim(),
      package_name: file.name,
      package_sha256: await sha256(await file.arrayBuffer()),
      package_size: file.size,
    };
    const row = await api<Batch>(base + "/" + parent.id + "/amendments", {
      method: "post",
      data,
      headers: { "Idempotency-Key": keyFor("amendment", [parent.id, data]) },
    });
    await upload(row.id, file);
    amendmentParent.value = undefined;
    await reload(row.id);
  });
}
function resume() {
  const row = selected.value;
  const file = retryFile.value;
  if (!row || !file) return;
  return perform("补传未完成，请选择与原登记摘要一致的文件。", async () => {
    await upload(row.id, file);
    await reload(row.id);
    retryFile.value = undefined;
  });
}
function act(row: Detail, action: string, values: Record<string, unknown>) {
  const data = { revision: row.revision, action, ...values };
  return perform("办理未完成，请核对状态、时间和凭据后重试。", async () => {
    await api(base + "/" + row.id + "/actions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": keyFor(action, [row.id, data]) },
    });
    await reload(row.id);
  });
}
async function decide(action: "approve" | "return") {
  const row = selected.value;
  if (!row) return;
  const note = await actionReason(
    action === "approve" ? "复核报送原件" : "退回报送批次",
    "填写核对依据或退回原因",
    250
  );
  if (note && selected.value?.id === row.id) await act(row, action, { reason: note });
}
function dispatch() {
  const row = selected.value;
  if (!row || !dispatchAt.value) return;
  return act(row, "dispatch", {
    dispatch_ref: dispatchRef.value.trim(),
    occurred_at: dispatchAt.value + "+08:00",
    reason: dispatchNote.value.trim(),
  });
}
function recordReceipt() {
  const row = selected.value;
  const stage = receiptStage.value;
  const file = receiptFile.value;
  if (!row || !stage || !file || !receiptAt.value) return;
  return perform("回执登记未完成，请核对阶段、时间及原文件后重试。", async () => {
    if (!file.size || file.size > 2 * 1024 * 1024) {
      error.value = "回执原件大小须在 1 字节至 2 MiB 之间。";
      return;
    }
    const params = {
      revision: row.revision,
      outcome: outcome.value,
      receipt_ref: receiptRef.value.trim(),
      dispatch_ref: row.dispatch_ref,
      package_sha256: row.package_sha256,
      checksum: await sha256(await file.arrayBuffer()),
      occurred_at: receiptAt.value + "+08:00",
      reported_rows: reportedRows.value,
      artifact_name: file.name,
    };
    await api(base + "/" + row.id + "/receipts/" + stage, {
      method: "post",
      params,
      data: file,
      headers: {
        "Idempotency-Key": keyFor(stage, [row.id, params]),
        "Content-Type": "application/octet-stream",
      },
    });
    await reload(row.id);
  });
}
async function download(event?: EventRecord) {
  const row = selected.value;
  if (!row) return;
  const note = await actionReason("提取原件", "填写提取用途", 250);
  if (!note || selected.value?.id !== row.id) return;
  return perform("原件提取失败，请核对授权。", async () => {
    const path = event ? "/receipts/" + event.id + "/download" : "/package/download";
    const { data } = await request<Blob>({
      url: "/hospital" + base + "/" + row.id + path,
      method: "post",
      data: { reason: note },
      responseType: "blob",
    });
    const href = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = href;
    link.download = event
      ? event.evidence.artifact_name || "receipt-" + event.id + ".bin"
      : row.package_name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 30_000);
  });
}
onMounted(() => refresh(0));
</script>

<style scoped>
.submissions,
.submission-detail {
  display: grid;
  gap: 14px;
}

.submission-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 0 16px;
}

.submission-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.submission-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.submission-grid :deep(.el-date-editor),
.submission-grid :deep(.el-input-number) {
  width: 100%;
}

.outcomes > div {
  padding: 12px;
  border: 1px solid var(--el-border-color-light);
}

.outcomes h4 {
  margin-top: 0;
}

.submission-detail dd {
  margin-inline-start: 0;
  overflow-wrap: anywhere;
}
</style>
