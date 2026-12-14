<template>
  <section v-loading="loading" class="custody">
    <div class="actions">
      <template v-if="versionId">
        <ElButton v-if="page?.can_loan" type="primary" @click="startRequest('loan')"
          >申请借阅</ElButton
        >
        <ElButton v-if="page?.can_transfer && page.paper_location" @click="startRequest('transfer')"
          >登记移交</ElButton
        >
        <ElButton v-if="page?.can_review" @click="startRequest('review')">发起复核</ElButton>
      </template>
      <ElRadioGroup v-else v-model="mode" @change="load(0)">
        <ElRadioButton value="work">借阅与移交待处理</ElRadioButton>
        <ElRadioButton value="reviews">到期复核</ElRadioButton>
      </ElRadioGroup>
      <ElButton :disabled="saving" @click="load(offset)">刷新</ElButton>
    </div>
    <dl v-if="versionId && page" class="metadata">
      <dt>当前纸质位置</dt>
      <dd>{{ page.paper_location || "未登记" }}</dd>
      <dt>复核到期日</dt>
      <dd>{{ page.review_due_on || "未设定" }}</dd>
    </dl>

    <ElForm v-if="requestKind" label-position="top" @submit.prevent="submitRequest">
      <h3>{{ requestLabels[requestKind] }}</h3>
      <div v-if="requestKind === 'loan'" class="fields">
        <ElFormItem label="借阅介质">
          <ElSelect v-model="medium">
            <ElOption value="electronic" label="电子档案" />
            <ElOption v-if="page?.paper_location" value="paper" label="纸质档案" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="归还截止日">
          <ElDatePicker v-model="due" type="date" value-format="YYYY-MM-DD" />
        </ElFormItem>
      </div>
      <ElFormItem v-if="requestKind === 'transfer'" label="接收后的纸质位置">
        <ElInput v-model="destination" maxlength="250" />
      </ElFormItem>
      <ElFormItem :label="requestKind === 'transfer' ? '接收人' : '经办审核人'">
        <ElSelect
          v-model="reviewer"
          filterable
          remote
          :remote-method="searchPeople"
          :loading="peopleLoading"
          placeholder="人员姓名或账号"
        >
          <ElOption
            v-for="person in people"
            :key="person.id"
            :value="person.id"
            :label="person.name + ' · ' + person.username"
          />
        </ElSelect>
        <ElButton
          v-if="morePeople !== null"
          link
          :disabled="peopleLoading"
          @click="loadPeople(morePeople)"
          >加载更多人员</ElButton
        >
      </ElFormItem>
      <ElFormItem :label="requestKind === 'loan' ? '借阅用途' : '业务依据'">
        <ElInput v-model="reason" type="textarea" maxlength="250" show-word-limit />
      </ElFormItem>
      <div class="actions">
        <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!validRequest"
          >提交申请</ElButton
        >
        <ElButton :disabled="saving" @click="requestKind = undefined">关闭表单</ElButton>
      </div>
    </ElForm>

    <p v-if="failed" role="alert">加载失败，可刷新重试。</p>
    <template v-else-if="!versionId && mode === 'reviews'">
      <p v-if="!dueItems.length && !loading">没有 30 日内到期或已到期的当前版本。</p>
      <ul v-else class="entries">
        <li v-for="item in dueItems" :key="item.version_id">
          <strong>{{ item.title }}</strong>
          <p>复核到期日 {{ item.due_on }}</p>
          <ElButton link type="primary" @click="emit('open', item.version_id)"
            >查看并办理复核</ElButton
          >
        </li>
      </ul>
    </template>
    <template v-else>
      <p v-if="!records.length && !loading">暂无档案保管记录。</p>
      <ul v-else class="entries">
        <li v-for="record in records" :key="record.id">
          <div class="actions">
            <strong>{{ kindLabels[record.kind] }} #{{ record.id }}</strong>
            <span>{{ record.title || "已作废版本 #" + record.version_id }}</span>
            <ElTag :type="record.date_status ? 'warning' : 'info'">{{
              record.date_status ? dateLabels[record.date_status] : statusLabels[record.status]
            }}</ElTag>
          </div>
          <p v-if="record.requested_by && record.reviewer_id">
            申请人 #{{ record.requested_by }} ·
            {{ record.kind === "transfer" ? "接收人" : "审核人" }} #{{ record.reviewer_id }}
            {{ record.closed_by ? " · 办结人 #" + record.closed_by : "" }}
          </p>
          <p v-if="record.reason">{{ record.reason }}</p>
          <p v-if="record.medium || record.paper_location">
            {{ record.medium ? mediumLabels[record.medium] : "" }} {{ record.paper_location }}
            {{ record.destination ? " → " + record.destination : "" }}
          </p>
          <p v-if="record.due_on">
            {{ record.kind === "loan" ? "归还截止日" : "复核到期日" }} {{ record.due_on }}
          </p>
          <p v-if="record.decision_note">审批意见 {{ record.decision_note }}</p>
          <p v-if="record.issued_at">发放时间 {{ formatTime(record.issued_at) }}</p>
          <p v-if="record.closed_at">
            {{ record.kind === "loan" && record.status === "completed" ? "归还时间" : "办结时间" }}
            {{ formatTime(record.closed_at) }}
          </p>
          <p v-if="record.next_review_on">
            {{ record.review_outcome === "retain" ? "继续使用" : "安排替换版本" }} · 下次复核
            {{ record.next_review_on }}
          </p>
          <div class="actions">
            <ElButton
              v-if="!versionId && record.title"
              link
              type="primary"
              @click="emit('open', record.version_id)"
              >打开版本记录</ElButton
            >
            <ElButton
              v-for="action in record.actions"
              :key="action"
              link
              type="primary"
              :disabled="saving"
              @click="chooseAction(record, action)"
            >
              {{
                action === "approve" && record.kind === "transfer"
                  ? "确认接收"
                  : actionLabels[action]
              }}
            </ElButton>
          </div>
        </li>
      </ul>
    </template>
    <div v-if="offset || page?.has_more" class="actions">
      <ElButton :disabled="!offset || loading || saving" @click="load(offset - 50)"
        >上一页</ElButton
      >
      <ElButton :disabled="!page?.has_more || loading || saving" @click="load(offset + 50)"
        >下一页</ElButton
      >
    </div>

    <ElDialog
      v-model="actionOpen"
      title="办理档案保管记录"
      width="min(92vw, 520px)"
      append-to-body
      destroy-on-close
    >
      <ElForm v-if="selected" label-position="top" @submit.prevent="submitAction">
        <p>{{ kindLabels[selected.kind] }} #{{ selected.id }} · {{ actionLabels[action] }}</p>
        <template v-if="reviewApproval">
          <ElFormItem label="复核结论">
            <ElSelect v-model="outcome">
              <ElOption value="retain" label="继续使用" />
              <ElOption value="replace" label="安排替换版本" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="下次复核日期">
            <ElDatePicker v-model="nextReview" type="date" value-format="YYYY-MM-DD" />
          </ElFormItem>
        </template>
        <ElFormItem label="办理说明">
          <ElInput v-model="note" type="textarea" maxlength="250" show-word-limit />
        </ElFormItem>
        <ElButton
          type="primary"
          native-type="submit"
          :loading="saving"
          :disabled="!note.trim() || (reviewApproval && !nextReview)"
          >确认办理</ElButton
        >
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "./intake";

type Kind = "loan" | "transfer" | "review";
type Medium = "paper" | "electronic";
type Action = "approve" | "reject" | "cancel" | "issue" | "return";
type Status = "pending" | "approved" | "active" | "completed" | "rejected" | "cancelled";
type DueReview = { version_id: number; title: string; due_on: string };
type CustodyRecord = {
  id: number;
  version_id: number;
  title: string | null;
  kind: Kind;
  status: Status;
  revision: number;
  reason?: string;
  requested_by?: number;
  reviewer_id?: number;
  closed_by?: number;
  medium?: Medium;
  paper_location?: string;
  destination?: string;
  due_on?: string;
  next_review_on?: string;
  review_outcome?: "retain" | "replace";
  decision_note?: string;
  issued_at?: string;
  closed_at?: string;
  date_status: "overdue" | "expired" | null;
  actions: Action[];
};
type Page = {
  items: CustodyRecord[] | DueReview[];
  has_more: boolean;
  can_loan?: boolean;
  can_transfer?: boolean;
  can_review?: boolean;
  paper_location?: string;
  review_due_on?: string;
};
type Person = { id: number; name: string; username: string };

const props = defineProps<{ versionId?: number; recordId?: number }>();
const emit = defineEmits<{ open: [versionId: number] }>();
const kindLabels = { loan: "借阅", transfer: "移交", review: "到期复核" };
const requestLabels = { loan: "申请借阅", transfer: "登记移交", review: "发起复核" };
const mediumLabels = { paper: "纸质档案", electronic: "电子档案" };
const statusLabels = {
  pending: "待审批",
  approved: "待发放",
  active: "借阅中",
  completed: "已办结",
  rejected: "已拒绝",
  cancelled: "已取消",
};
const dateLabels = { overdue: "逾期未归还", expired: "申请期限已过" };
const actionLabels = {
  approve: "批准",
  reject: "拒绝",
  cancel: "撤回申请",
  issue: "确认发放",
  return: "登记归还",
};
const formatTime = (time: string) => new Date(time).toLocaleString();
const page = ref<Page>();
const records = computed(() => (page.value?.items ?? []) as CustodyRecord[]);
const dueItems = computed(() => (page.value?.items ?? []) as DueReview[]);
const mode = ref<"work" | "reviews">("work");
const offset = ref(0);
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
const requestKind = ref<Kind>();
const reason = ref("");
const medium = ref<Medium>("electronic");
const due = ref("");
const destination = ref("");
const reviewer = ref<number>();
const people = ref<Person[]>([]);
const peopleLoading = ref(false);
const morePeople = ref<number | null>(null);
const actionOpen = ref(false);
const selected = ref<CustodyRecord>();
const action = ref<Action>("approve");
const note = ref("");
const outcome = ref<"retain" | "replace">("retain");
const nextReview = ref("");
const reviewApproval = computed(
  () => selected.value?.kind === "review" && action.value === "approve"
);
const validRequest = computed(
  () =>
    !!reviewer.value &&
    !!reason.value.trim() &&
    (requestKind.value !== "loan" || !!due.value) &&
    (requestKind.value !== "transfer" || !!destination.value.trim())
);
const path = computed(() =>
  props.versionId ? `/archive-versions/${props.versionId}/custody` : "/archive-custody"
);
let lastRequest = 0;
let lastPeopleRequest = 0;
let peopleQuery = "";
let pending: { body: string; key: string } | undefined;

async function load(start: number) {
  const request = ++lastRequest;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page>(path.value, {
      params: {
        offset: start,
        mode: props.versionId ? undefined : mode.value,
        record_id: props.recordId,
      },
    });
    if (request === lastRequest) {
      page.value = result;
      offset.value = start;
    }
  } catch {
    if (request === lastRequest) {
      page.value = undefined;
      failed.value = true;
    }
  } finally {
    if (request === lastRequest) loading.value = false;
  }
}

function startRequest(kind: Kind) {
  if (saving.value) return;
  requestKind.value = kind;
  reason.value = "";
  medium.value = "electronic";
  due.value = "";
  destination.value = "";
  reviewer.value = undefined;
  pending = undefined;
  searchPeople("");
}

function searchPeople(value: string) {
  peopleQuery = value;
  people.value = people.value.filter((person) => person.id === reviewer.value);
  morePeople.value = null;
  void loadPeople(0);
}

async function loadPeople(after: number) {
  const request = ++lastPeopleRequest;
  peopleLoading.value = true;
  try {
    const result = await api<{ items: Person[]; after: number | null }>(path.value + "/reviewers", {
      params: { after, keyword: peopleQuery },
    });
    if (request !== lastPeopleRequest) return;
    people.value = [
      ...new Map([...people.value, ...result.items].map((person) => [person.id, person])).values(),
    ];
    morePeople.value = result.after;
  } catch {
    // The request client displays the error.
  } finally {
    if (request === lastPeopleRequest) peopleLoading.value = false;
  }
}

async function submitRequest() {
  if (!validRequest.value || saving.value || loading.value) return;
  const data = {
    kind: requestKind.value,
    reviewer_id: reviewer.value,
    reason: reason.value.trim(),
    medium: requestKind.value === "loan" ? medium.value : undefined,
    due_on: requestKind.value === "loan" ? due.value : undefined,
    destination: requestKind.value === "transfer" ? destination.value.trim() : undefined,
  };
  const body = JSON.stringify(data);
  if (pending?.body !== body) pending = { body, key: newKey() };
  saving.value = true;
  try {
    await api(path.value, { method: "post", data, headers: { "Idempotency-Key": pending.key } });
    requestKind.value = undefined;
    await load(0);
  } catch {
    // The request client displays the error.
  } finally {
    saving.value = false;
  }
}

function chooseAction(record: CustodyRecord, chosen: Action) {
  selected.value = record;
  action.value = chosen;
  note.value = "";
  outcome.value = "retain";
  nextReview.value = "";
  actionOpen.value = true;
}

async function submitAction() {
  if (!selected.value || saving.value || !note.value.trim()) return;
  saving.value = true;
  try {
    await api(`/archive-custody/${selected.value.id}/actions`, {
      method: "post",
      data: {
        revision: selected.value.revision,
        action: action.value,
        note: note.value.trim(),
        outcome: reviewApproval.value ? outcome.value : undefined,
        next_review_on: reviewApproval.value ? nextReview.value : undefined,
      },
    });
    actionOpen.value = false;
    await load(0);
  } catch {
    await load(offset.value);
    const refreshed = records.value.find((entry) => entry.id === selected.value?.id);
    if (refreshed?.revision !== selected.value?.revision) actionOpen.value = false;
  } finally {
    saving.value = false;
  }
}

onMounted(() => void load(0));
</script>

<style scoped>
.custody,
.entries {
  display: grid;
  gap: 0.75rem;
}
.entries {
  padding: 0;
  margin: 0;
  list-style: none;
}
.entries li {
  padding-bottom: 0.65rem;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--el-border-color-light);
}
.entries p {
  margin: 0.3rem 0;
}
.actions,
.fields {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.metadata {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 0.25rem 0.75rem;
  margin: 0;
}
.metadata dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
