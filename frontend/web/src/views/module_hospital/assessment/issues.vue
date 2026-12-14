<template>
  <section v-loading="loading" class="issues">
    <div class="actions">
      <ElSelect v-model="status" class="filter" aria-label="问题状态" @change="load(0)">
        <ElOption label="未关闭" value="active" /><ElOption label="全部状态" value="all" />
        <ElOption
          v-for="(label, value) in issueStates"
          :key="value"
          :label="label"
          :value="value"
        />
      </ElSelect>
      <ElCheckbox v-model="mine" @change="load(0)">我办理的</ElCheckbox>
      <ElButton v-if="nodeId && canManage" type="primary" @click="formOpen = !formOpen">{{
        inspection ? "登记巡查发现" : "登记评审差距"
      }}</ElButton>
      <ElButton link @click="load(offset)">刷新</ElButton>
    </div>
    <ElForm
      v-if="formOpen && nodeId"
      label-position="top"
      :disabled="saving"
      @submit.prevent="dispatch"
    >
      <ElFormItem label="问题标题"><ElInput v-model="form.title" maxlength="150" /></ElFormItem>
      <ElFormItem :label="inspection ? '巡查发现' : '条款差距与依据'"
        ><ElInput v-model="form.finding" type="textarea" maxlength="2000"
      /></ElFormItem>
      <ElFormItem label="反馈及整改要求"
        ><ElInput v-model="form.measure" type="textarea" maxlength="2000"
      /></ElFormItem>
      <ElFormItem label="整改责任人"
        ><AssessmentPeople v-model="form.assignee_id" :path="peoplePath"
      /></ElFormItem>
      <ElFormItem label="复核人"
        ><AssessmentPeople v-model="form.reviewer_id" :path="peoplePath"
      /></ElFormItem>
      <ElFormItem label="整改时限"
        ><ElDatePicker v-model="form.due_on" type="date" value-format="YYYY-MM-DD"
      /></ElFormItem>
      <ElButton type="primary" native-type="submit" :loading="saving">派发整改</ElButton>
    </ElForm>
    <p v-if="failed" role="alert">问题清单加载失败，可刷新重试。</p>
    <p v-else-if="!rows.length">没有符合条件的问题。</p>
    <ul v-else class="records">
      <li v-for="row in rows" :key="row.id">
        <div class="actions">
          <strong>{{ row.title }}</strong>
          <ElTag :type="row.overdue ? 'warning' : 'info'"
            >{{ issueStates[row.status] }}{{ row.overdue ? " · 已逾期" : "" }}</ElTag
          >
          <ElButton link type="primary" @click="openIssue(row)">办理详情</ElButton>
        </div>
        <p>
          {{ row.node_code ? row.node_code + " · " : "" }}{{ row.node_title }} ·
          {{ row.due_on }} 截止
        </p>
      </li>
    </ul>
    <div v-if="offset || more" class="actions">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
    <ElDialog
      v-model="detailOpen"
      title="整改办理记录"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <section v-loading="detailLoading" v-if="detail" class="issues">
        <h3>{{ detail.title }}</h3>
        <div class="actions">
          <ElTag>{{ issueStates[detail.status] }}</ElTag
          ><span>整改期限 {{ detail.due_on }} · 第 {{ detail.attempt }} 次举证</span>
        </div>
        <p>{{ inspection ? "发现" : "条款差距" }} {{ detail.finding }}</p>
        <p>反馈及整改要求 {{ detail.measure }}</p>
        <p>责任人 #{{ detail.assignee_id }} · 复核人 #{{ detail.reviewer_id }}</p>
        <div class="actions">
          <ElButton
            v-if="detail.can_attach"
            type="primary"
            :disabled="saving"
            @click="pickerOpen = true"
            >选取整改证据</ElButton
          >
          <ElButton
            v-for="action in detail.actions"
            :key="action"
            :disabled="saving"
            @click="act(action)"
            >{{ issueLabels[action] }}</ElButton
          >
          <ElButton v-if="detail.can_reassign" link :disabled="saving" @click="showReassign"
            >调整分工</ElButton
          >
        </div>
        <ElForm
          v-if="reassignOpen"
          label-position="top"
          :disabled="saving"
          @submit.prevent="saveReassign"
        >
          <ElFormItem label="整改责任人"
            ><AssessmentPeople v-model="assignment.assignee_id" :path="peoplePath"
          /></ElFormItem>
          <ElFormItem label="复核人"
            ><AssessmentPeople v-model="assignment.reviewer_id" :path="peoplePath"
          /></ElFormItem>
          <ElFormItem label="调整依据"
            ><ElInput v-model="assignment.reason" type="textarea" maxlength="500"
          /></ElFormItem>
          <ElButton native-type="submit" :loading="saving">保存分工</ElButton>
        </ElForm>
        <h4>整改举证</h4>
        <p v-if="!detail.proofs.length">暂无举证。</p>
        <ul v-else class="records">
          <li v-for="proof in detail.proofs" :key="proof.id">
            <div class="actions">
              <strong>第 {{ proof.target_revision }} 次 · {{ proofStates[proof.status] }}</strong>
              <span>{{
                proof.source
                  ? proof.source.title + " · 第 " + proof.source.version_no + " 版"
                  : "来源当前不可访问"
              }}</span>
              <ElButton
                v-if="proof.source"
                link
                type="primary"
                @click="openSource(proof.source.version_id)"
                >打开来源</ElButton
              >
            </div>
            <p v-if="proof.reason">{{ proof.reason }}</p>
          </li>
        </ul>
        <h4>办理历史</h4>
        <ul class="records">
          <li v-for="event in detail.history" :key="event.id">
            <strong>{{ issueLabels[event.action] }} · 修订 {{ event.revision }}</strong>
            <p>
              #{{ event.actor_id }} · {{ new Date(event.created_at).toLocaleString() }} ·
              {{ event.reason }}
            </p>
          </li>
        </ul>
      </section>
      <p v-else-if="!detailLoading" role="alert">整改详情当前不可访问。</p>
    </ElDialog>
    <EvidencePicker v-model="pickerOpen" @select="pick" />
    <ElDialog
      v-model="proofOpen"
      title="登记整改举证"
      append-to-body
      width="min(94vw, 540px)"
      destroy-on-close
    >
      <ElForm v-if="candidate" label-position="top" @submit.prevent="attach">
        <p>
          {{ candidate.title }} · 第 {{ candidate.version_no }} 版{{
            candidate.page_label ? " · " + candidate.page_label : ""
          }}
        </p>
        <ElFormItem label="整改支撑理由"
          ><ElInput v-model="proofReason" type="textarea" maxlength="250"
        /></ElFormItem>
        <ElButton
          type="primary"
          native-type="submit"
          :loading="saving"
          :disabled="!proofReason.trim()"
          >登记举证</ElButton
        >
      </ElForm>
    </ElDialog>
    <ElDialog
      v-model="sourceOpen"
      title="整改证据来源"
      append-to-body
      width="min(94vw, 720px)"
      destroy-on-close
    >
      <template v-if="source">
        <strong>{{ source.title }} · 第 {{ source.version_no }} 版</strong>
        <ArchiveDelivery
          v-if="source.can_preview || source.can_download"
          :resource-id="source.resource_id"
          :can-preview="source.can_preview"
          :can-download="source.can_download"
        />
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { defineAsyncComponent, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, newKey } from "../archive/intake";
import EvidencePicker from "../archive/evidence-picker.vue";
import type { EvidenceSource } from "../archive/search-types";
import AssessmentPeople from "./assessment-people.vue";
import {
  actionReason,
  issueLabels,
  issueStates,
  type IssueState,
  type ReviewEvent,
} from "./review-ui";
import type { Page } from "./types";

const ArchiveDelivery = defineAsyncComponent(() => import("../archive/delivery.vue"));
const props = defineProps<{
  roundPath: string;
  peoplePath: string;
  nodeId?: number;
  canManage?: boolean;
  inspection: boolean;
}>();
type Issue = {
  id: number;
  title: string;
  status: IssueState;
  node_id: number;
  node_title: string;
  node_code: string;
  origin_round_id?: number;
  due_on: string;
  overdue: boolean;
};
type Proof = {
  id: number;
  target_revision: number;
  status: "candidate" | "confirmed" | "discarded";
  reason: string | null;
  source: EvidenceSource | null;
};
type IssueDetail = Issue & {
  revision: number;
  attempt: number;
  finding: string;
  measure: string;
  assignee_id: number;
  reviewer_id: number;
  can_attach: boolean;
  can_reassign: boolean;
  actions: string[];
  proofs: Proof[];
  history: ReviewEvent[];
};
type Source = EvidenceSource & { resource_id: number; can_preview: boolean; can_download: boolean };
const proofStates = { candidate: "候选证据", confirmed: "已确认", discarded: "已退回或撤回" };
const rows = ref<Issue[]>([]);
const status = ref("active");
const mine = ref(false);
const loading = ref(false);
const failed = ref(false);
const offset = ref(0);
const more = ref(false);
const formOpen = ref(false);
const detailOpen = ref(false);
const detailLoading = ref(false);
const detail = ref<IssueDetail>();
const saving = ref(false);
const reassignOpen = ref(false);
const pickerOpen = ref(false);
const proofOpen = ref(false);
const candidate = ref<EvidenceSource>();
const proofReason = ref("");
const sourceOpen = ref(false);
const source = ref<Source>();
const form = reactive({
  title: "",
  finding: "",
  measure: "",
  due_on: "",
  assignee_id: undefined as number | undefined,
  reviewer_id: undefined as number | undefined,
});
const assignment = reactive({
  assignee_id: undefined as number | undefined,
  reviewer_id: undefined as number | undefined,
  reason: "",
});
let listRequest = 0;
let detailRequest = 0;
let currentPath = "";
let issueKey: { value: string; key: string } | undefined;
let proofKey: { value: string; key: string } | undefined;

async function load(start: number) {
  const request = ++listRequest;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Issue>>(props.roundPath + "/issues", {
      params: { offset: start, status: status.value, mine: mine.value, node_id: props.nodeId },
    });
    if (request !== listRequest) return;
    rows.value = result.items;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    if (request === listRequest) {
      failed.value = true;
      rows.value = [];
    }
  } finally {
    if (request === listRequest) loading.value = false;
  }
}
async function dispatch() {
  if (saving.value || !props.nodeId) return;
  if (
    !form.title.trim() ||
    !form.finding.trim() ||
    !form.measure.trim() ||
    !form.assignee_id ||
    !form.reviewer_id ||
    !form.due_on
  ) {
    ElMessage.warning("请填写问题、整改要求、经办人员和时限。");
    return;
  }
  const value = JSON.stringify(form);
  if (issueKey?.value !== value) issueKey = { value, key: newKey() };
  saving.value = true;
  try {
    await api(`${props.roundPath}/nodes/${props.nodeId}/issues`, {
      method: "post",
      data: form,
      headers: { "Idempotency-Key": issueKey.key },
    });
    issueKey = undefined;
    formOpen.value = false;
    Object.assign(form, {
      title: "",
      finding: "",
      measure: "",
      due_on: "",
      assignee_id: undefined,
      reviewer_id: undefined,
    });
    status.value = "active";
    await load(0);
  } catch {
    // Keep the request key and form when the reply is lost.
  } finally {
    saving.value = false;
  }
}
async function openIssue(row: Issue) {
  const origin = row.origin_round_id
    ? props.roundPath.replace(/\/rounds\/\d+$/, "/rounds/" + row.origin_round_id)
    : props.roundPath;
  currentPath = `${origin}/nodes/${row.node_id}/issues/${row.id}`;
  detail.value = undefined;
  reassignOpen.value = false;
  detailOpen.value = true;
  await loadDetail();
}
async function loadDetail() {
  const request = ++detailRequest;
  detailLoading.value = true;
  try {
    const result = await api<IssueDetail>(currentPath);
    if (request === detailRequest) detail.value = result;
  } catch {
    if (request === detailRequest) detail.value = undefined;
  } finally {
    if (request === detailRequest) detailLoading.value = false;
  }
}
async function update(request: () => Promise<unknown>) {
  if (saving.value) return false;
  saving.value = true;
  try {
    await request();
    return true;
  } catch {
    return false;
  } finally {
    await Promise.all([loadDetail(), load(offset.value)]);
    saving.value = false;
  }
}
async function act(action: string) {
  const revision = detail.value?.revision;
  if (revision == null || saving.value) return;
  const reason = await actionReason(issueLabels[action] || "办理整改");
  if (reason)
    await update(() =>
      api(currentPath + "/actions", { method: "post", data: { action, revision, reason } })
    );
}
function pick(value: EvidenceSource) {
  candidate.value = value;
  proofReason.value = "";
  proofKey = undefined;
  proofOpen.value = true;
}
async function attach() {
  if (!candidate.value || !proofReason.value.trim() || !detail.value) return;
  const data = {
    source_version_id: candidate.value.version_id,
    chunk_key: candidate.value.chunk_key,
    reason: proofReason.value.trim(),
  };
  const value = JSON.stringify(data);
  if (proofKey?.value !== value) proofKey = { value, key: newKey() };
  if (
    await update(() =>
      api(currentPath + "/proofs", {
        method: "post",
        data,
        headers: { "Idempotency-Key": proofKey?.key },
      })
    )
  )
    proofOpen.value = false;
}
function showReassign() {
  Object.assign(assignment, {
    assignee_id: detail.value?.assignee_id,
    reviewer_id: detail.value?.reviewer_id,
    reason: "",
  });
  reassignOpen.value = true;
}
async function saveReassign() {
  const revision = detail.value?.revision;
  if (
    !assignment.assignee_id ||
    !assignment.reviewer_id ||
    !assignment.reason.trim() ||
    revision == null
  )
    return;
  if (
    await update(() =>
      api(currentPath + "/reassign", { method: "post", data: { ...assignment, revision } })
    )
  )
    reassignOpen.value = false;
}
async function openSource(id: number) {
  try {
    source.value = await api<Source>(`/archive-versions/${id}`);
    sourceOpen.value = true;
  } catch {
    // The shared request client reports the error.
  }
}
onMounted(() => void load(0));
</script>
<style scoped>
.issues,
.records {
  display: grid;
  gap: 0.65rem;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.filter {
  width: 9rem;
}
.records {
  margin: 0;
  padding: 0;
  list-style: none;
}
.records li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding-block: 0.35rem;
  overflow-wrap: anywhere;
}
p,
h3,
h4 {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
