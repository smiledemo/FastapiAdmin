<template>
  <section v-loading="loading" class="flow">
    <div class="actions">
      <h3>审批与发布</h3>
      <ElTag v-if="record && !record.reference_only">{{ workflowLabels[record.state] }}</ElTag>
      <span v-if="record?.is_current">当前正式版</span>
      <ElButton link :disabled="saving" @click="refresh">刷新流程</ElButton>
    </div>
    <p v-if="failed" role="alert">流程信息加载失败，可刷新重试。</p>
    <template v-if="record">
      <p v-if="record.submission_blocker" class="hint">{{ record.submission_blocker }}</p>
      <dl v-if="record.approval" class="summary">
        <dt>{{ record.reference_only ? "关联的历史审批" : "最近一次审批" }}</dt>
        <dd>{{ approvalLabels[record.approval.status] }}</dd>
        <dt>主责提交人</dt>
        <dd>#{{ record.approval.submitted_by }}</dd>
        <dt>审核人编号</dt>
        <dd>#{{ record.approval.reviewer_id }}</dd>
        <template v-if="record.approval.substitute_id">
          <dt>替补审核人</dt>
          <dd>
            #{{ record.approval.substitute_id }} ·
            {{ record.approval.escalated_at ? "已启用" : "待启用" }}
          </dd>
        </template>
        <template v-if="record.approval.collaborators?.length">
          <dt>协同顺序</dt>
          <dd>
            <ol class="responsible-list">
              <li v-for="member in record.approval.collaborators" :key="member.user_id">
                #{{ member.user_id }} · {{ member.completed_at ? "已确认" : "待确认" }}
              </li>
            </ol>
          </dd>
        </template>
        <dt>受理期限</dt>
        <dd>{{ formatTime(record.approval.due_at) }}</dd>
        <template v-if="record.approval.submission_note">
          <dt>提交说明</dt>
          <dd>{{ record.approval.submission_note }}</dd>
        </template>
        <template v-if="record.approval.decision_note">
          <dt>处理原因</dt>
          <dd>{{ record.approval.decision_note }}</dd>
        </template>
      </dl>

      <ElButton
        v-if="record.actions.includes('submit') && !submitting"
        type="primary"
        @click="openSubmit"
        >提交审核</ElButton
      >
      <ElForm
        v-if="record.actions.includes('submit') && submitting"
        label-position="top"
        :disabled="saving"
        @submit.prevent="submit"
      >
        <ElFormItem label="查找审核人">
          <div class="actions">
            <ElInput
              v-model="keyword"
              placeholder="姓名或账号"
              maxlength="64"
              @keyup.enter.prevent="findReviewers()"
            />
            <ElButton :loading="reviewersLoading" @click="findReviewers()">查找</ElButton>
            <ElButton
              v-if="cursor !== null"
              :disabled="reviewersLoading"
              @click="findReviewers(cursor)"
              >加载更多</ElButton
            >
          </div>
        </ElFormItem>
        <ElFormItem label="指定审核人">
          <ElSelect v-model="recipient" placeholder="选择审核人" filterable>
            <ElOption
              v-for="person in reviewers"
              :key="person.id"
              :value="person.id"
              :label="person.name + '（' + person.username + '）'"
            />
          </ElSelect>
        </ElFormItem>
        <p v-if="!reviewersLoading && !reviewers.length" class="hint">
          当前查询范围内没有可选审核人，请调整搜索条件或联系医院权限管理员。
        </p>
        <ElFormItem label="替补审核人（选填）">
          <ElSelect v-model="substitute" placeholder="选择替补审核人" clearable filterable>
            <ElOption
              v-for="person in reviewers"
              :key="person.id"
              :value="person.id"
              :disabled="recipient === person.id"
              :label="person.name + '（' + person.username + '）'"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="协同人员（按选择顺序依次确认）">
          <ElSelect
            v-model="collaborators"
            multiple
            :multiple-limit="10"
            collapse-tags
            filterable
            remote
            :remote-method="searchCollaborators"
            :loading="collaboratorsLoading"
            placeholder="输入姓名或账号"
          >
            <ElOption
              v-for="person in collaboratorsAvailable"
              :key="person.id"
              :value="person.id"
              :disabled="recipient === person.id || substitute === person.id"
              :label="person.name + '（' + person.username + '）'"
            />
          </ElSelect>
          <ElButton
            v-if="collaboratorCursor !== null"
            link
            :disabled="collaboratorsLoading"
            @click="findCollaborators(collaboratorCursor)"
            >加载更多协同人员</ElButton
          >
        </ElFormItem>
        <ElFormItem label="受理期限（天）">
          <ElInputNumber v-model="dueDays" :min="1" :max="30" step-strict />
        </ElFormItem>
        <ElFormItem label="提交说明（选填）">
          <ElInput v-model="note" type="textarea" :rows="2" maxlength="250" />
        </ElFormItem>
        <div class="actions">
          <ElButton
            type="primary"
            native-type="submit"
            :loading="saving"
            :disabled="!recipient || !dueDays || !rolesDistinct"
            >确认提交</ElButton
          >
          <ElButton @click="submitting = false">取消</ElButton>
        </div>
      </ElForm>
      <div v-if="availableActions.length || record.can_collaborate" class="actions">
        <ElButton
          v-if="record.can_collaborate"
          type="primary"
          :disabled="saving || loading"
          @click="confirmCollaboration"
          >协同确认</ElButton
        >
        <ElButton
          v-for="action in availableActions"
          :key="action"
          :type="
            action === 'void'
              ? 'danger'
              : action === 'approve' || action === 'publish'
                ? 'primary'
                : 'default'
          "
          :disabled="saving || loading"
          @click="act(action)"
          >{{ buttonLabel(action) }}</ElButton
        >
      </div>

      <div class="actions">
        <ElButton link @click="toggleHistory">{{
          showHistory ? "收起审核历史" : "查看审核历史"
        }}</ElButton>
      </div>
      <div v-if="showHistory" v-loading="historyLoading" class="history">
        <p v-if="!history.length">暂无审核记录。</p>
        <article v-for="entry in history" :key="entry.id">
          <strong
            >{{ approvalLabels[entry.status] }} · 提交修订 {{ entry.submitted_revision }}</strong
          >
          <p>
            {{ formatTime(entry.submitted_at) }} · 提交人 {{ entry.submitted_by }} · 审核人
            {{ entry.reviewer_id }}
          </p>
          <p v-if="entry.submission_note">{{ entry.submission_note }}</p>
          <p v-if="entry.decided_at">
            {{ formatTime(entry.decided_at) }} · {{ entry.decision_note || "已处理" }}
          </p>
        </article>
        <div class="actions">
          <ElButton
            v-if="historyOffset > 0"
            :disabled="historyLoading"
            @click="loadHistory(historyOffset - 50)"
            >上一页</ElButton
          >
          <ElButton
            v-if="history.length === 50"
            :disabled="historyLoading"
            @click="loadHistory(historyOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "./intake";
import {
  approvalLabels,
  workflowLabels,
  type Approval,
  type WorkflowAction,
  type WorkflowState,
} from "./workflow";

type Reviewer = { id: number; name: string; username: string };
type Result = {
  state: WorkflowState;
  is_current: boolean;
  revision: number;
  approval?: Approval | null;
};
type Status = Result & {
  actions: WorkflowAction[];
  submission_blocker?: string | null;
  reference_only?: boolean;
  can_collaborate?: boolean;
};
type Transition = Exclude<WorkflowAction, "submit">;

const props = defineProps<{ versionId: number; approvalId?: number }>();
const emit = defineEmits<{ change: [result: Result] }>();
const endpoint = `/archive-versions/${props.versionId}`;
const loading = ref(false);
const failed = ref(false);
const saving = ref(false);
const record = ref<Status>();
const submitting = ref(false);
const recipient = ref<number>();
const substitute = ref<number>();
const collaborators = ref<number[]>([]);
const collaboratorsAvailable = ref<Reviewer[]>([]);
const collaboratorsLoading = ref(false);
const collaboratorCursor = ref<number | null>(null);
const rolesDistinct = computed(() => {
  const people = [recipient.value, substitute.value, ...collaborators.value].filter(Boolean);
  return people.length === new Set(people).size;
});
let collaboratorQuery = "";
let collaboratorRequest = 0;
const dueDays = ref<number>(7);
const note = ref("");
const keyword = ref("");
const reviewers = ref<Reviewer[]>([]);
const cursor = ref<number | null>(null);
const reviewersLoading = ref(false);
const showHistory = ref(false);
const historyLoading = ref(false);
const historyOffset = ref(0);
const history = ref<Approval[]>([]);
const availableActions = computed(() =>
  (record.value?.actions || []).filter((action): action is Transition => action !== "submit")
);
const formatTime = (value: string) => new Date(value).toLocaleString();

const actions: Record<Transition, string> = {
  approve: "审核通过",
  return: "退回修改",
  withdraw: "撤回审核",
  publish: "发布为当前正式版",
  archive: "归档",
  void: "作废",
};

function buttonLabel(action: Transition) {
  if (action === "publish" && record.value?.state !== "approved") return "设为当前正式版";
  return actions[action];
}

async function refresh() {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    record.value = await api<Status>(endpoint + "/workflow", {
      params: { approval_id: props.approvalId },
    });
  } catch {
    record.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function findReviewers(after = 0) {
  if (reviewersLoading.value) return;
  reviewersLoading.value = true;
  try {
    const result = await api<{ items: Reviewer[]; after: number | null }>(endpoint + "/reviewers", {
      params: { after, keyword: keyword.value.trim() },
    });
    if (after) reviewers.value = [...reviewers.value, ...result.items];
    else {
      const selected = reviewers.value.filter(
        (person) => person.id === recipient.value || person.id === substitute.value
      );
      reviewers.value = [
        ...new Map([...selected, ...result.items].map((person) => [person.id, person])).values(),
      ];
    }
    cursor.value = result.after;
  } catch {
    // The request client displays the error.
  } finally {
    reviewersLoading.value = false;
  }
}

function searchCollaborators(value: string) {
  collaboratorQuery = value.trim();
  collaboratorCursor.value = null;
  void findCollaborators(0);
}

async function findCollaborators(after = 0) {
  const request = ++collaboratorRequest;
  collaboratorsLoading.value = true;
  try {
    const result = await api<{ items: Reviewer[]; after: number | null }>(endpoint + "/reviewers", {
      params: { after, keyword: collaboratorQuery, role: "collaborator" },
    });
    if (request !== collaboratorRequest) return;
    const keep = after
      ? collaboratorsAvailable.value
      : collaboratorsAvailable.value.filter((person) => collaborators.value.includes(person.id));
    collaboratorsAvailable.value = [
      ...new Map([...keep, ...result.items].map((person) => [person.id, person])).values(),
    ];
    collaboratorCursor.value = result.after;
  } catch {
    // The request client displays the error.
  } finally {
    if (request === collaboratorRequest) collaboratorsLoading.value = false;
  }
}

function openSubmit() {
  submitting.value = true;
  void findReviewers();
  searchCollaborators("");
}

async function changed(result: Result) {
  submitting.value = false;
  emit("change", result);
  if (result.state === "voided") return;
  await refresh();
  if (showHistory.value) await loadHistory(0);
}

async function submit() {
  if (saving.value || !record.value || !recipient.value || !dueDays.value || !rolesDistinct.value)
    return;
  saving.value = true;
  try {
    const result = await api<Result>(endpoint + "/submit", {
      method: "post",
      data: {
        revision: record.value.revision,
        reviewer_id: recipient.value,
        substitute_id: substitute.value || undefined,
        collaborator_ids: collaborators.value,
        due_days: dueDays.value,
        note: note.value,
      },
    });
    ElMessage.success("已提交审核");
    await changed(result);
  } catch {
    await refresh();
  } finally {
    saving.value = false;
  }
}

async function confirmCollaboration() {
  const current = record.value;
  if (saving.value || !current?.approval || !current.can_collaborate) return;
  saving.value = true;
  try {
    await api(`/work-items/${current.approval.id}/actions`, {
      method: "post",
      data: { action: "collaborate", revision: current.revision },
    });
    ElMessage.success("已协同确认");
  } catch {
    // The request client displays the error.
  } finally {
    await refresh();
    if (showHistory.value) await loadHistory(0);
    saving.value = false;
  }
}

async function act(action: Transition) {
  if (!record.value || saving.value) return;
  const revision = record.value.revision;
  const approvalId = record.value.approval?.id;
  const reason = await ElMessageBox.prompt(
    action === "void" ? "作废后将停止在线查看和交付。请输入作废原因。" : "请输入处理原因。",
    buttonLabel(action),
    {
      inputValidator: (value) =>
        Boolean(value?.trim() && value.trim().length <= 250) || "请输入 1 至 250 个字符",
    }
  ).catch(() => null);
  if (!reason || saving.value) return;
  saving.value = true;
  const decision = action === "approve" || action === "return" || action === "withdraw";
  try {
    const result = await api<Result>(
      decision ? `/archive-approvals/${approvalId}/decisions` : endpoint + "/" + action,
      {
        method: "post",
        data: { revision, reason: reason.value.trim(), ...(decision ? { decision: action } : {}) },
      }
    );
    ElMessage.success(action === "void" ? "档案已作废" : "处理已完成");
    await changed(result);
  } catch {
    await refresh();
  } finally {
    saving.value = false;
  }
}

async function loadHistory(offset: number) {
  historyLoading.value = true;
  try {
    history.value = await api<Approval[]>(endpoint + "/approvals", { params: { offset } });
    historyOffset.value = offset;
  } catch {
    // The request client displays the error.
  } finally {
    historyLoading.value = false;
  }
}

function toggleHistory() {
  showHistory.value = !showHistory.value;
  if (showHistory.value) void loadHistory(0);
}

onMounted(refresh);
</script>

<style scoped>
.flow {
  display: grid;
  gap: 0.75rem;
  border-top: 1px solid var(--el-border-color-light);
  padding-top: 0.875rem;
  margin-top: 0.875rem;
}
.flow h3,
.flow p,
.flow dl {
  margin: 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions > :deep(.el-input) {
  width: min(100%, 13rem);
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.4rem 0.75rem;
}
.summary dt,
.hint {
  color: var(--el-text-color-secondary);
}
.summary dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.history {
  display: grid;
  gap: 0.75rem;
}
.history article {
  display: grid;
  gap: 0.25rem;
  overflow-wrap: anywhere;
  border-left: 2px solid var(--el-border-color);
  padding-left: 0.75rem;
}
.responsible-list {
  padding-left: 1.35rem;
  margin: 0;
}
</style>
