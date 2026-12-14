<template>
  <section class="rollout" v-loading="loading">
    <header class="toolbar">
      <h2>推广与运维移交</h2>
      <ElButton @click="refresh">刷新</ElButton>
      <ElButton v-if="manage" type="primary" @click="newProgram">新建推广计划</ElButton>
    </header>
    <p v-if="failed" role="alert">推广台账加载失败，请刷新重试。</p>
    <ElSelect v-model="selectedId" placeholder="选择推广计划" @change="loadDetail">
      <ElOption
        v-for="row in programs"
        :key="row.id"
        :value="row.id"
        :label="row.title + ' · ' + statuses[row.status]"
      />
    </ElSelect>
    <div class="toolbar">
      <ElButton :disabled="!offset" @click="loadPrograms(offset - 30)">上一页</ElButton>
      <ElButton :disabled="programs.length < 30" @click="loadPrograms(offset + 30)"
        >下一页</ElButton
      >
    </div>
    <ElEmpty
      v-if="!detail && !programs.length && !loading && !failed"
      description="暂无可查看的推广计划"
    />
    <template v-if="detail">
      <div class="toolbar">
        <h3>{{ detail.title }}</h3>
        <ElTag>{{ statuses[detail.status] }}</ElTag>
      </div>
      <dl class="summary">
        <dt>推广范围</dt>
        <dd>{{ detail.scope_name }}</dd>
        <dt>试点科室</dt>
        <dd>{{ deptNames(detail.pilot_department_ids) }}</dd>
        <dt>已验收科室</dt>
        <dd>{{ verifiedDepartments }} / {{ detail.departments.length }}</dd>
      </dl>
      <div class="toolbar">
        <h3>推广批次</h3>
        <ElButton
          v-if="manage && detail.status === 'planning' && remaining.length"
          @click="editBatch()"
        >
          新增批次
        </ElButton>
      </div>
      <ElEmpty v-if="!detail.batches.length" description="尚未登记推广批次" />
      <article v-for="batch in detail.batches" :key="batch.id" class="batch">
        <div class="toolbar">
          <h4>第 {{ batch.sequence }} 批 · {{ batch.name }}</h4>
          <ElTag
            :type="
              batch.status === 'verified'
                ? 'success'
                : batch.status === 'paused'
                  ? 'warning'
                  : 'info'
            "
          >
            {{ statuses[batch.status] }}
          </ElTag>
        </div>
        <dl class="summary">
          <dt>科室</dt>
          <dd>{{ deptNames(batch.department_ids) }}</dd>
          <dt>培训名册</dt>
          <dd>
            {{ batch.attendee_count }} 人<span v-if="batch.roster.length">
              · {{ batch.roster.map((u) => u.name).join("、") }}</span
            >
          </dd>
          <template v-for="(event, key) in batch.evidence" :key="key">
            <template v-if="event">
              <dt>{{ actionLabels[key] }}</dt>
              <dd>{{ event.reference }} · {{ dateLabel(event.at) }}</dd>
            </template>
          </template>
        </dl>
        <div v-if="manage && detail.status === 'planning'" class="toolbar">
          <ElButton v-if="batch.status === 'draft'" @click="editBatch(batch)">编辑批次</ElButton>
          <ElButton
            v-for="action in availableActions(batch)"
            :key="action"
            :disabled="['launch', 'resume'].includes(action) && !priorVerified(batch)"
            @click="openAction(action, batch.id)"
            >{{ actionLabels[action] }}</ElButton
          >
        </div>
      </article>
      <div class="toolbar">
        <h3>运维移交</h3>
        <ElButton
          v-if="manage && detail.status === 'planning'"
          type="primary"
          :disabled="verifiedDepartments !== detail.departments.length"
          @click="newHandoff"
          >提交移交</ElButton
        >
        <ElButton v-if="manage && detail.status === 'handoff'" @click="openAction('withdraw')"
          >撤回移交</ElButton
        >
        <ElButton v-if="detail.can_accept" type="primary" @click="openAction('accept')"
          >确认接收</ElButton
        >
      </div>
      <p v-if="!detail.handoff">全部科室通过批次验收后，可提交资料并指定接收人。</p>
      <dl v-else class="summary">
        <dt>接收人</dt>
        <dd>{{ detail.handoff.receiver_name }}</dd>
        <template v-for="field in handoffFields" :key="field.key">
          <dt>{{ field.label }}</dt>
          <dd>{{ detail.handoff[field.key] }}</dd>
        </template>
        <dt>提交时间</dt>
        <dd>{{ dateLabel(detail.handoff.submitted_at) }}</dd>
        <template v-if="detail.accepted_at">
          <dt>接收凭据</dt>
          <dd>{{ detail.handoff.receipt }} · {{ dateLabel(detail.accepted_at) }}</dd>
        </template>
      </dl>
    </template>

    <ElDialog
      v-model="dialogOpen"
      :title="dialogTitle"
      width="min(560px, 94vw)"
      :close-on-click-modal="false"
    >
      <ElForm v-if="dialog === 'program'" label-position="top" @submit.prevent="saveProgram">
        <ElFormItem label="计划编码"
          ><ElInput v-model="programForm.code" maxlength="48"
        /></ElFormItem>
        <ElFormItem label="计划名称"
          ><ElInput v-model="programForm.title" maxlength="120"
        /></ElFormItem>
        <ElFormItem label="范围类型">
          <ElRadioGroup v-model="programForm.scope_kind" @change="changeKind">
            <ElRadioButton value="campus">院区</ElRadioButton
            ><ElRadioButton value="unit">业务中心</ElRadioButton>
          </ElRadioGroup>
        </ElFormItem>
        <ElFormItem label="目标范围">
          <ElSelect v-model="programForm.scope_id" @change="loadScope">
            <ElOption
              v-for="target in targets[programForm.scope_kind]"
              :key="target.id"
              :label="target.name"
              :value="target.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="已试点科室">
          <ElSelect v-model="programForm.pilot_department_ids" multiple filterable>
            <ElOption v-for="dept in scope" :key="dept.id" :label="dept.name" :value="dept.id" />
          </ElSelect>
        </ElFormItem>
        <ElButton native-type="submit" type="primary" :loading="saving" :disabled="!programValid"
          >登记计划</ElButton
        >
      </ElForm>
      <ElForm v-else-if="dialog === 'batch'" label-position="top" @submit.prevent="saveBatch">
        <ElFormItem label="批次名称"
          ><ElInput v-model="batchForm.name" maxlength="100"
        /></ElFormItem>
        <ElFormItem label="批次科室">
          <ElSelect v-model="batchForm.department_ids" multiple filterable :disabled="pilotBatch">
            <ElOption
              v-for="dept in batchDepartments"
              :key="dept.id"
              :label="dept.name"
              :value="dept.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="培训人员">
          <ElInput
            v-model="keyword"
            placeholder="搜索姓名或登录账号"
            maxlength="64"
            @keydown.enter.prevent="findPeople(0)"
          />
          <div class="toolbar">
            <ElButton native-type="button" @click="findPeople(0)">查询</ElButton>
            <ElButton :disabled="!peopleOffset" @click="findPeople(peopleOffset - 50)"
              >上一页</ElButton
            >
            <ElButton :disabled="peopleCount < 50" @click="findPeople(peopleOffset + 50)"
              >下一页</ElButton
            >
          </div>
          <ElCheckboxGroup v-model="batchForm.attendee_ids" @change="rememberPeople">
            <ElCheckbox v-for="person in personOptions" :key="person.id" :value="person.id">{{
              person.name
            }}</ElCheckbox>
          </ElCheckboxGroup>
          <p>已选 {{ batchForm.attendee_ids.length }} 人。每个科室至少登记一人。</p>
        </ElFormItem>
        <ElButton
          native-type="submit"
          type="primary"
          :loading="saving"
          :disabled="
            !batchForm.name.trim() ||
            !batchForm.department_ids.length ||
            !batchForm.attendee_ids.length
          "
        >
          保存批次
        </ElButton>
      </ElForm>
      <ElForm v-else-if="dialog === 'handoff'" label-position="top" @submit.prevent="submitHandoff">
        <ElFormItem label="运维接收人">
          <ElSelect
            v-model="receiverId"
            filterable
            remote
            :remote-method="findReceivers"
            placeholder="输入姓名或登录账号"
          >
            <ElOption
              v-for="person in receivers"
              :key="person.id"
              :label="person.name + '（' + person.username + '）'"
              :value="person.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-for="field in handoffFields" :key="field.key" :label="field.label">
          <ElInput
            v-model="handoffForm[field.key]"
            maxlength="250"
            placeholder="填写院内记录编号或受控文档路径"
          />
        </ElFormItem>
        <ElButton
          native-type="submit"
          type="primary"
          :loading="saving"
          :disabled="!receiverId || handoffFields.some((field) => !handoffForm[field.key].trim())"
          >提交移交</ElButton
        >
      </ElForm>
      <ElForm v-else-if="dialog === 'action'" label-position="top" @submit.prevent="saveAction">
        <ElFormItem :label="referenceLabels[action]">
          <ElInput v-model="reference" type="textarea" maxlength="250" show-word-limit />
        </ElFormItem>
        <ElButton
          native-type="submit"
          type="primary"
          :loading="saving"
          :disabled="!reference.trim()"
          >确认</ElButton
        >
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../archive/intake";

defineProps<{ manage: boolean }>();
const path = "/rollouts";
type Named = { id: number; name: string; code: string };
type Person = { id: number; name: string; username: string };
type Attendee = { user_id: number; name: string; username: string; dept_id: number };
type BatchAction = "train" | "launch" | "pause" | "resume" | "verify" | "reopen";
type Action = BatchAction | "withdraw" | "accept";
type Batch = {
  id: number;
  sequence: number;
  name: string;
  department_ids: number[];
  status: "draft" | "trained" | "active" | "paused" | "verified";
  roster: Array<{ user_id: number; name: string }>;
  attendee_count: number;
  evidence: Partial<Record<BatchAction, { reference: string; at: string }>>;
};
type Program = { id: number; title: string; status: "planning" | "handoff" | "accepted" };
type ScopeKind = "campus" | "unit";
const handoffFields = [
  { key: "runbook", label: "运维手册及发布回退方案" },
  { key: "on_call", label: "值班人员、职责及升级路径" },
  { key: "monitoring", label: "监控及告警接收验证" },
  { key: "recovery", label: "备份恢复与容量验收记录" },
  { key: "business_acceptance", label: "业务与安全验收记录" },
  { key: "training_support", label: "培训材料及支持渠道" },
] as const;
type HandoffKey = (typeof handoffFields)[number]["key"];
type Handoff = Record<HandoffKey, string> & {
  receiver_name: string;
  submitted_at: string;
  receipt?: string;
};
type Detail = Program & {
  scope_name: string;
  departments: Named[];
  pilot_department_ids: number[];
  batches: Batch[];
  handoff: Handoff | null;
  can_accept: boolean;
  accepted_at: string | null;
};
const statuses = {
  planning: "批次推进中",
  handoff: "待运维接收",
  accepted: "已移交",
  draft: "待培训",
  trained: "待启用",
  active: "运行观察中",
  paused: "已暂停",
  verified: "已验收",
};
const actionLabels: Record<Action, string> = {
  train: "确认培训",
  launch: "登记启用",
  pause: "登记暂停",
  resume: "登记恢复",
  verify: "登记验收",
  reopen: "重开培训",
  withdraw: "撤回移交",
  accept: "确认接收",
};
const referenceLabels: Record<Action, string> = {
  train: "培训签到与考核记录",
  launch: "上线窗口及发布检查记录",
  pause: "暂停原因及处置单",
  resume: "恢复验证及批准记录",
  verify: "业务验收及问题闭环记录",
  reopen: "重开培训原因",
  withdraw: "撤回原因",
  accept: "运维接收凭据",
};

const dialog = ref<"program" | "batch" | "handoff" | "action">("program");
const dialogOpen = ref(false);
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
const programs = ref<Program[]>([]);
const detail = ref<Detail>();
const selectedId = ref<number>();
const offset = ref(0);
const targets = ref<Record<ScopeKind, Named[]>>({ campus: [], unit: [] });
const scope = ref<Named[]>([]);
const programForm = reactive({
  code: "",
  title: "",
  scope_kind: "campus" as ScopeKind,
  scope_id: undefined as number | undefined,
  pilot_department_ids: [] as number[],
});
const batchForm = reactive({
  name: "",
  department_ids: [] as number[],
  attendee_ids: [] as number[],
});
const batchId = ref<number>();
const keyword = ref("");
const peopleOffset = ref(0);
const peopleCount = ref(0);
const attendees = ref<Attendee[]>([]);
const selectedPeople = ref<Batch["roster"]>([]);
const receivers = ref<Person[]>([]);
const receiverId = ref<number>();
const handoffForm = reactive(
  Object.fromEntries(handoffFields.map(({ key }) => [key, ""])) as Record<HandoffKey, string>
);
const action = ref<Action>("train");
const reference = ref("");
const actionBatchId = ref<number>();
const reviewedSubmission = ref<string>();
const dialogTitle = computed(
  () =>
    ({
      program: "新建推广计划",
      batch: batchId.value ? "编辑推广批次" : "新增推广批次",
      handoff: "提交运维移交",
      action: actionLabels[action.value],
    })[dialog.value]
);
const programValid = computed(
  () =>
    programForm.code.trim() &&
    programForm.title.trim() &&
    programForm.scope_id &&
    programForm.pilot_department_ids.length &&
    programForm.pilot_department_ids.length < scope.value.length
);
const verifiedDepartments = computed(
  () =>
    detail.value?.batches
      .filter((batch) => batch.status === "verified")
      .reduce((count, batch) => count + batch.department_ids.length, 0) ?? 0
);
const remaining = computed(
  () =>
    detail.value?.departments.filter(
      (dept) => !detail.value?.batches.some((batch) => batch.department_ids.includes(dept.id))
    ) ?? []
);
const pilotBatch = computed(
  () => !detail.value?.batches.length || detail.value.batches[0]?.id === batchId.value
);
const batchDepartments = computed(() => {
  const program = detail.value;
  if (!program) return [];
  if (pilotBatch.value)
    return program.departments.filter((dept) => program.pilot_department_ids.includes(dept.id));
  const existing =
    program.batches.find((batch) => batch.id === batchId.value)?.department_ids ?? [];
  return program.departments.filter(
    (dept) => existing.includes(dept.id) || remaining.value.some((item) => item.id === dept.id)
  );
});
const personOptions = computed(() => {
  const people = new Map<number, string>();
  for (const person of selectedPeople.value) {
    if (batchForm.attendee_ids.includes(person.user_id)) people.set(person.user_id, person.name);
  }
  for (const person of attendees.value) {
    if (batchForm.department_ids.includes(person.dept_id)) {
      people.set(person.user_id, person.name + "（" + person.username + "）");
    }
  }
  return Array.from(people, ([id, name]) => ({ id, name }));
});

function dateLabel(value: string) {
  return new Date(value).toLocaleString("zh-CN");
}
function deptNames(ids: number[]) {
  return detail.value?.departments
    .filter((dept) => ids.includes(dept.id))
    .map((dept) => dept.name)
    .join("、");
}
function priorVerified(batch: Batch) {
  return detail.value?.batches.every(
    (item) => item.sequence >= batch.sequence || item.status === "verified"
  );
}
function availableActions(batch: Batch): BatchAction[] {
  return (
    {
      draft: ["train"],
      trained: ["launch", "reopen"],
      active: ["verify", "pause"],
      paused: ["resume", "reopen"],
      verified: [],
    } satisfies Record<Batch["status"], BatchAction[]>
  )[batch.status];
}

async function loadPrograms(page: number, preferred?: number) {
  loading.value = true;
  failed.value = false;
  try {
    programs.value = await api<Program[]>(path, { params: { offset: page } });
    offset.value = page;
    selectedId.value = preferred ?? programs.value[0]?.id;
    await loadDetail();
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function loadDetail() {
  const id = selectedId.value;
  detail.value = undefined;
  if (!id) return;
  try {
    const data = await api<Detail>(path + "/" + id);
    if (id === selectedId.value) detail.value = data;
  } catch {
    failed.value = true;
  }
}
function refresh() {
  return loadPrograms(offset.value, selectedId.value);
}

async function save(submit: () => Promise<unknown>, success: (result: unknown) => Promise<void>) {
  if (saving.value) return;
  saving.value = true;
  try {
    const result = await submit();
    dialogOpen.value = false;
    ElMessage.success("已记录");
    await success(result);
  } catch {
    // The request interceptor displays the server's validation message.
  } finally {
    saving.value = false;
  }
}

async function newProgram() {
  targets.value = await api<typeof targets.value>(path + "/targets");
  Object.assign(programForm, {
    code: "",
    title: "",
    scope_kind: "campus",
    scope_id: undefined,
    pilot_department_ids: [],
  });
  scope.value = [];
  dialog.value = "program";
  dialogOpen.value = true;
}
function changeKind() {
  programForm.scope_id = undefined;
  programForm.pilot_department_ids = [];
  scope.value = [];
}
async function loadScope() {
  programForm.pilot_department_ids = [];
  scope.value = [];
  const { scope_kind, scope_id } = programForm;
  if (!scope_id) return;
  const items = await api<Named[]>(
    path + "/targets/" + scope_kind + "/" + scope_id + "/departments"
  );
  if (scope_id === programForm.scope_id && scope_kind === programForm.scope_kind)
    scope.value = items;
}
function saveProgram() {
  void save(
    () => api<Program>(path, { method: "post", data: programForm }),
    (result) => loadPrograms(0, (result as Program).id)
  );
}
function editBatch(batch?: Batch) {
  batchId.value = batch?.id;
  batchForm.name = batch?.name ?? "";
  batchForm.department_ids = [
    ...(batch?.department_ids ??
      (pilotBatch.value ? (detail.value?.pilot_department_ids ?? []) : [])),
  ];
  batchForm.attendee_ids = (batch?.roster ?? []).map((person) => person.user_id);
  selectedPeople.value = batch?.roster ?? [];
  keyword.value = "";
  attendees.value = [];
  peopleCount.value = 0;
  peopleOffset.value = 0;
  dialog.value = "batch";
  dialogOpen.value = true;
  void findPeople(0);
}
function rememberPeople() {
  const current = new Set(batchForm.attendee_ids);
  selectedPeople.value = personOptions.value
    .filter((person) => current.has(person.id))
    .map(({ id, name }) => ({ user_id: id, name }));
}
async function findPeople(page: number) {
  rememberPeople();
  const items = await api<Attendee[]>(path + "/" + selectedId.value + "/attendees", {
    params: { keyword: keyword.value, offset: page },
  });
  attendees.value = items;
  peopleOffset.value = page;
  peopleCount.value = items.length;
}
function saveBatch() {
  const url =
    path + "/" + selectedId.value + "/batches" + (batchId.value ? "/" + batchId.value : "");
  void save(() => api(url, { method: batchId.value ? "put" : "post", data: batchForm }), refresh);
}
function newHandoff() {
  receiverId.value = undefined;
  receivers.value = [];
  for (const field of handoffFields) handoffForm[field.key] = "";
  dialog.value = "handoff";
  dialogOpen.value = true;
}
async function findReceivers(phrase: string) {
  receivers.value = phrase.trim()
    ? await api<Person[]>("/foundation/people", { params: { keyword: phrase.trim().slice(0, 64) } })
    : [];
}
function submitHandoff() {
  void save(
    () =>
      api(path + "/" + selectedId.value + "/handoff", {
        method: "post",
        data: { ...handoffForm, receiver_id: receiverId.value },
      }),
    refresh
  );
}
function openAction(value: Action, id?: number) {
  action.value = value;
  actionBatchId.value = id;
  reviewedSubmission.value = detail.value?.handoff?.submitted_at;
  reference.value = "";
  dialog.value = "action";
  dialogOpen.value = true;
}
function saveAction() {
  const url =
    path +
    "/" +
    selectedId.value +
    (actionBatchId.value
      ? "/batches/" + actionBatchId.value + "/actions"
      : "/handoff/" + action.value);
  const data = {
    reference: reference.value.trim(),
    action: action.value,
    submitted_at: reviewedSubmission.value,
  };
  void save(() => api(url, { method: "post", data }), refresh);
}
onMounted(() => loadPrograms(0));
</script>

<style scoped>
.rollout {
  max-width: 940px;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-block: 12px;
}
.toolbar :deep(.el-button) {
  margin: 0;
}
.toolbar :is(h2, h3, h4) {
  margin: 0;
}
.batch {
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  padding: 0 14px 10px;
  margin-bottom: 12px;
}
.summary {
  display: grid;
  grid-template-columns: minmax(90px, 160px) minmax(0, 1fr);
  gap: 8px 12px;
}
.summary dt {
  color: var(--el-text-color-secondary);
}
.summary dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
