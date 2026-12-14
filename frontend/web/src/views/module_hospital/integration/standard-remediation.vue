<template>
  <section v-loading="busy" class="remediation">
    <div class="remediation-actions">
      <h3>院省整改复核</h3>
      <ElButton :disabled="busy" @click="refresh(0)">刷新</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>

    <details v-if="page?.can_dispatch">
      <summary>派发整改或关联重复差异</summary>
      <ElForm label-position="top" :disabled="busy" @submit.prevent="dispatch">
        <div class="remediation-grid">
          <ElFormItem label="已确认归因编号">
            <ElInputNumber
              v-model="attributionId"
              :min="1"
              :precision="0"
              :controls="false"
              :disabled="!!props.attributionId"
            />
          </ElFormItem>
          <ElFormItem label="既有整改编号（关联重复差异时填写）">
            <ElInputNumber v-model="existingId" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <template v-if="!existingId">
            <ElFormItem label="整改标题"><ElInput v-model="title" maxlength="150" /></ElFormItem>
            <ElFormItem label="主责人员编号"
              ><ElInputNumber v-model="assigneeId" :min="1" :controls="false"
            /></ElFormItem>
            <ElFormItem label="复核人员编号"
              ><ElInputNumber v-model="reviewerId" :min="1" :controls="false"
            /></ElFormItem>
            <ElFormItem label="整改时限"
              ><ElDatePicker v-model="dueOn" value-format="YYYY-MM-DD"
            /></ElFormItem>
            <ElFormItem label="分级">
              <ElSelect v-model="severity">
                <ElOption
                  v-for="(label, key) in severities"
                  :key="key"
                  :value="key"
                  :label="label"
                />
              </ElSelect>
            </ElFormItem>
          </template>
        </div>
        <ElFormItem :label="existingId ? '重复差异说明' : '整改要求'">
          <ElInput v-model="measure" :maxlength="existingId ? 250 : 2000" type="textarea" />
        </ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="busy || !canDispatch">
          {{ existingId ? "关联既有整改" : "派发整改" }}
        </ElButton>
      </ElForm>
    </details>
    <div class="remediation-actions">
      <ElCheckbox v-model="mine" :disabled="busy" @change="refresh(0)">与我有关</ElCheckbox>
      <ElSelect v-model="filter" aria-label="整改任务状态" :disabled="busy" @change="refresh(0)">
        <ElOption label="办理中" value="active" />
        <ElOption label="已关闭" value="closed" />
        <ElOption label="全部" value="all" />
      </ElSelect>
    </div>
    <p v-if="page && !page.items.length">暂无符合条件的整改任务。</p>
    <article v-for="item in page?.items" :key="item.id" class="remediation-entry">
      <div>
        <strong>#{{ item.id }} · {{ item.title }}</strong>
        <p>
          {{ severities[item.severity] }} · {{ statuses[item.status] }} · {{ item.due_on }}
          <span v-if="item.overdue"> · 已逾期</span>
        </p>
      </div>
      <ElButton link type="primary" :disabled="busy" @click="open(item.id)">办理记录</ElButton>
    </article>
    <div v-if="offset || page?.has_more" class="remediation-actions">
      <ElButton :disabled="busy || !offset" @click="refresh(offset - 50)">上一页任务</ElButton>
      <ElButton :disabled="busy || !page?.has_more" @click="refresh(offset + 50)"
        >下一页任务</ElButton
      >
    </div>

    <section v-if="detail" class="remediation-detail">
      <h4>整改 #{{ detail.id }} · {{ detail.title }}</h4>
      <p>
        主责 #{{ detail.assignee_id }} · 复核 #{{ detail.reviewer_id }} · 第
        {{ detail.attempt }} 次举证
        <span v-if="detail.escalated_to"> · 已升级至 #{{ detail.escalated_to }}</span>
      </p>
      <p>{{ detail.measure }}</p>
      <p v-if="detail.outcome">结论 {{ outcomes[detail.outcome] }}</p>
      <details>
        <summary>原归因及重复差异</summary>
        <ul>
          <li v-for="source in detail.sources" :key="source.attribution_id">
            归因 #{{ source.attribution_id }} · 报送批次 #{{ source.submission_id }} · 核对运行 #{{
              source.run_id
            }}
            · 中间库 #{{ source.warehouse_id }}
          </li>
        </ul>
      </details>
      <ElForm
        v-if="detail.actions.length"
        label-position="top"
        :disabled="busy"
        @submit.prevent="act"
      >
        <div class="remediation-grid">
          <ElFormItem label="办理动作">
            <ElSelect v-model="action">
              <ElOption
                v-for="key in detail.actions"
                :key="key"
                :label="actions[key] || key"
                :value="key"
              />
            </ElSelect>
          </ElFormItem>
          <template v-if="action === 'submit'">
            <ElFormItem label="举证类型">
              <ElSelect v-model="proofKind">
                <ElOption label="重采或重算后的院省核对" value="rematch" />
                <ElOption label="误报说明" value="false_positive" />
              </ElSelect>
            </ElFormItem>
            <ElFormItem v-if="proofKind === 'rematch'" label="新的院省核对运行编号">
              <ElInputNumber v-model="proofRun" :min="1" :controls="false" />
            </ElFormItem>
            <ElFormItem label="举证编号"><ElInput v-model="proofRef" maxlength="120" /></ElFormItem>
          </template>
          <ElFormItem v-if="action === 'escalate'" label="升级接收人编号">
            <ElInputNumber v-model="escalateTo" :min="1" :controls="false" />
          </ElFormItem>
          <template v-if="action === 'reassign'">
            <ElFormItem label="主责人员编号"
              ><ElInputNumber v-model="newAssignee" :min="1" :controls="false"
            /></ElFormItem>
            <ElFormItem label="复核人员编号"
              ><ElInputNumber v-model="newReviewer" :min="1" :controls="false"
            /></ElFormItem>
            <ElFormItem label="调整时限（可选）"
              ><ElDatePicker v-model="newDue" value-format="YYYY-MM-DD"
            /></ElFormItem>
          </template>
        </div>
        <ElFormItem label="办理说明"><ElInput v-model="note" maxlength="250" /></ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="busy || !canAct"
          >保存办理记录</ElButton
        >
      </ElForm>
      <h4>办理历史</h4>
      <ul>
        <li v-for="event in detail.history" :key="event.id">
          {{ actions[event.action] || event.action }} · {{ event.reason }} · 办理人 #{{
            event.actor_id
          }}
          · {{ formatTime(event.created_at) }}
          <span v-if="event.evidence.proof?.restricted"> · 当前无权查看复核运行</span>
          <span v-else-if="event.evidence.proof">
            · {{ proofLabels[event.evidence.proof.kind] }} {{ event.evidence.proof.evidence_ref }}
            <span v-if="event.evidence.proof.run_id">
              · 复核运行 #{{ event.evidence.proof.run_id }}</span
            >
            <details v-if="event.evidence.proof.comparison?.length">
              <summary>原运行与复核运行的批次差异数</summary>
              <p>结合本次整改的具体举证确认原因和处理结果。</p>
              <ul>
                <li v-for="entry in event.evidence.proof.comparison" :key="entry.run_id">
                  原运行 #{{ entry.run_id }} 有 {{ entry.before }} 项，复核运行有
                  {{ entry.after }} 项
                </li>
              </ul>
            </details>
          </span>
        </li>
      </ul>
      <div v-if="historyOffset || detail.history_truncated" class="remediation-actions">
        <ElButton :disabled="busy || !historyOffset" @click="readHistory(historyOffset - 50)"
          >上一页历史</ElButton
        >
        <ElButton
          :disabled="busy || !detail.history_truncated"
          @click="readHistory(historyOffset + 50)"
          >下一页历史</ElButton
        >
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";

type Task = {
  id: number;
  title: string;
  measure: string;
  due_on: string;
  severity: string;
  status: string;
  overdue: boolean;
  assignee_id: number;
  reviewer_id: number;
  escalated_to: number | null;
  attempt: number;
  revision: number;
  outcome: string | null;
  actions: string[];
};
type Origin = {
  attribution_id: number;
  submission_id: number;
  run_id: number;
  warehouse_id: number;
};
type Event = {
  id: number;
  action: string;
  reason: string;
  actor_id: number;
  created_at: string;
  evidence: {
    proof?: {
      kind: string;
      evidence_ref?: string;
      run_id?: number | null;
      restricted?: boolean;
      comparison?: { run_id: number; before: number; after: number }[];
    };
  };
};
type Detail = Task & { sources: Origin[]; history: Event[]; history_truncated: boolean };
type Page = { items: Task[]; has_more: boolean; can_dispatch: boolean };

const props = defineProps<{ attributionId?: number }>();
const path = "/integration/standard-remediation";
const page = ref<Page>();
const offset = ref(0);
const historyOffset = ref(0);
const error = ref("");
const busy = ref(false);
const mine = ref(!props.attributionId);
const filter = ref(props.attributionId ? "all" : "active");
const detail = ref<Detail>();
const attributionId = ref(props.attributionId);
const existingId = ref<number>();
const title = ref("");
const measure = ref("");
const assigneeId = ref<number>();
const reviewerId = ref<number>();
const dueOn = ref("");
const severity = ref("normal");
const action = ref("");
const note = ref("");
const proofKind = ref("rematch");
const proofRun = ref<number>();
const proofRef = ref("");
const escalateTo = ref<number>();
const newAssignee = ref<number>();
const newReviewer = ref<number>();
const newDue = ref("");
const cached = new Map<string, { fingerprint: string; token: string }>();
let pendingLink: { fingerprint: string; revision: number } | undefined;

const severities: Record<string, string> = { normal: "一般", high: "较高", urgent: "紧急" };
const statuses: Record<string, string> = {
  assigned: "已派发",
  in_progress: "办理中",
  pending_review: "待复核",
  closed: "已关闭",
};
const actions: Record<string, string> = {
  dispatch: "派发整改",
  start: "开始办理",
  submit: "提交举证",
  return: "退回整改",
  close: "复核关闭",
  withdraw: "撤回举证",
  escalate: "逾期升级",
  reassign: "调整分工",
  link_repeat: "关联重复差异",
};
const proofLabels: Record<string, string> = { rematch: "重采重算举证", false_positive: "误报说明" };
const outcomes: Record<string, string> = { rematch: "复核通过", false_positive: "误报确认" };
const canDispatch = computed(
  () =>
    !!(
      attributionId.value &&
      measure.value.trim() &&
      (existingId.value ||
        (title.value.trim() && assigneeId.value && reviewerId.value && dueOn.value))
    )
);
const canAct = computed(
  () =>
    !!(
      action.value &&
      note.value.trim() &&
      (action.value !== "submit" ||
        (proofRef.value.trim() && (proofKind.value === "false_positive" || proofRun.value))) &&
      (action.value !== "escalate" || escalateTo.value) &&
      (action.value !== "reassign" || (newAssignee.value && newReviewer.value))
    )
);

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
}

function requestKey(operation: string, data: unknown) {
  const fingerprint = JSON.stringify(data);
  const previous = cached.get(operation);
  if (previous?.fingerprint === fingerprint) return previous.token;
  const token = newKey();
  cached.set(operation, { fingerprint, token });
  return token;
}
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
async function readPage(pageOffset: number) {
  page.value = await api<Page>(path, {
    params: {
      offset: pageOffset,
      status: filter.value,
      mine: mine.value,
      attribution_id: props.attributionId,
    },
  });
  offset.value = pageOffset;
}
function refresh(pageOffset: number) {
  return perform("整改列表加载失败。", () => readPage(pageOffset));
}
async function readDetail(id: number, pageOffset = 0) {
  detail.value = await api<Detail>(path + "/" + id, { params: { offset: pageOffset } });
  historyOffset.value = pageOffset;
}
function open(id: number) {
  action.value = "";
  note.value = "";
  proofRef.value = "";
  proofRun.value = undefined;
  escalateTo.value = undefined;
  return perform("整改详情加载失败。", () => readDetail(id));
}
function readHistory(pageOffset: number) {
  const id = detail.value?.id;
  if (id) return perform("办理历史加载失败。", () => readDetail(id, pageOffset));
}
function dispatch() {
  if (!canDispatch.value) return;
  const target = existingId.value;
  return perform("登记未完成，请核对归因、责任人员及任务状态。", async () => {
    let task: Task;
    if (target) {
      const link = { attribution_id: attributionId.value, reason: measure.value.trim() };
      const fingerprint = JSON.stringify([target, link]);
      if (pendingLink?.fingerprint !== fingerprint) {
        const existing = await api<Task>(path + "/" + target);
        pendingLink = { fingerprint, revision: existing.revision };
      }
      const data = { ...link, revision: pendingLink.revision };
      task = await api<Task>(path + "/" + target + "/occurrences", {
        method: "post",
        data,
        headers: { "Idempotency-Key": requestKey("link", [target, data]) },
      });
      pendingLink = undefined;
      cached.delete("link");
    } else {
      const data = {
        attribution_id: attributionId.value,
        title: title.value.trim(),
        measure: measure.value.trim(),
        severity: severity.value,
        assignee_id: assigneeId.value,
        reviewer_id: reviewerId.value,
        due_on: dueOn.value,
      };
      task = await api<Task>(path, {
        method: "post",
        data,
        headers: { "Idempotency-Key": requestKey("dispatch", data) },
      });
    }
    action.value = "";
    await readDetail(task.id);
    await readPage(0);
  });
}
function act() {
  const task = detail.value;
  if (!task || !canAct.value) return;
  const data = {
    action: action.value,
    reason: note.value.trim(),
    revision: task.revision,
    proof:
      action.value === "submit"
        ? {
            kind: proofKind.value,
            evidence_ref: proofRef.value.trim(),
            run_id: proofKind.value === "rematch" ? proofRun.value : null,
          }
        : null,
    escalated_to: action.value === "escalate" ? escalateTo.value : null,
    assignee_id: action.value === "reassign" ? newAssignee.value : null,
    reviewer_id: action.value === "reassign" ? newReviewer.value : null,
    due_on: action.value === "reassign" ? newDue.value || null : null,
  };
  return perform("办理未完成，请核对举证、分工及任务状态。", async () => {
    await api(path + "/" + task.id + "/actions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": requestKey("act", [task.id, data]) },
    });
    action.value = "";
    note.value = "";
    proofRun.value = undefined;
    proofRef.value = "";
    await readDetail(task.id);
    await readPage(0);
  });
}
onMounted(() => refresh(0));
</script>

<style scoped>
.remediation,
.remediation-detail {
  display: grid;
  gap: 12px;
}

.remediation-actions,
.remediation-entry {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
}

.remediation-entry {
  justify-content: space-between;
  padding: 8px 12px;
  border: 1px solid var(--el-border-color-light);
}

.remediation-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 185px), 1fr));
  gap: 0 12px;
}
</style>
