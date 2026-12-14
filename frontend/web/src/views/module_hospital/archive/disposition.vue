<template>
  <section v-loading="loading" class="disposition">
    <p v-if="failed" role="alert">未能加载档案处置数据，请刷新重试。</p>
    <div v-if="selected" class="actions">
      <ElButton v-if="!versionId" @click="back">返回处置清单</ElButton>
      <ElButton v-if="details?.can_destroy" type="warning" @click="start('destroy')"
        >申请销毁</ElButton
      >
      <ElButton v-if="details?.can_transfer" @click="start('transfer')">申请正式移交</ElButton>
      <ElButton v-if="details?.can_hold" @click="start('hold')">暂停处置</ElButton>
    </div>
    <dl v-if="details" class="metadata">
      <dt>档案</dt>
      <dd>{{ details.title }} · 第 {{ details.version_no }} 版</dd>
      <dt>保管期限参考日</dt>
      <dd>{{ details.due_on || "永久保管或期限资料未齐" }}</dd>
      <dt>纸件当前位置</dt>
      <dd>{{ details.paper_location || "未登记" }}</dd>
      <template v-if="details.custodian">
        <dt>正式保管方</dt>
        <dd>{{ details.custodian }}</dd>
      </template>
      <template v-if="details.is_held"
        ><dt>处置限制</dt>
        <dd>有未解除的暂停记录</dd></template
      >
      <template v-if="details.is_protected"
        ><dt>引用保护</dt>
        <dd>该版本留作业务引用，禁止销毁</dd></template
      >
      <template v-if="details.has_pending"
        ><dt>审批进度</dt>
        <dd>本版本有办理中的处置</dd></template
      >
    </dl>
    <ElCard v-if="kind">
      <template #header>{{ kindLabels[kind] }}</template>
      <ElForm label-position="top" @submit.prevent="submit">
        <ElAlert
          v-if="kind === 'destroy'"
          type="warning"
          :closable="false"
          title="审批通过后，按院方流程核对暂停状态和销毁凭据，再登记执行。"
        />
        <ElFormItem
          :label="
            kind === 'hold'
              ? '暂停案号或指令编号'
              : kind === 'destroy'
                ? '保管制度及条款编号'
                : '移交依据或任务编号'
          "
        >
          <ElInput v-model="basis" maxlength="250" />
        </ElFormItem>
        <ElFormItem v-if="kind === 'destroy'" label="制度确认的保管届满日">
          <ElDatePicker v-model="policyDue" type="date" value-format="YYYY-MM-DD" />
        </ElFormItem>
        <template v-if="kind === 'transfer'">
          <ElFormItem label="接收部门或保管方"
            ><ElInput v-model="destination" maxlength="250"
          /></ElFormItem>
          <ElFormItem v-if="details?.paper_location" label="新纸件位置（随正式档案移交时填写）">
            <ElInput v-model="paperDestination" maxlength="250" />
          </ElFormItem>
        </template>
        <ElFormItem
          :label="kind === 'hold' ? '解除经办人' : kind === 'destroy' ? '独立审核人' : '保管接收人'"
        >
          <ElSelect
            v-model="reviewerId"
            filterable
            remote
            :remote-method="searchPeople"
            placeholder="输入姓名或登录账号"
            :loading="peopleLoading"
          >
            <ElOption
              v-for="person in people"
              :key="person.id"
              :value="person.id"
              :label="person.name + ' · ' + person.username"
            />
          </ElSelect>
          <ElButton v-if="peopleAfter !== null" link @click="loadPeople(peopleAfter)"
            >更多人员</ElButton
          >
        </ElFormItem>
        <ElFormItem label="登记原因"
          ><ElInput v-model="reason" type="textarea" maxlength="250"
        /></ElFormItem>
        <div class="actions">
          <ElButton native-type="submit" type="primary" :loading="saving" :disabled="!ready"
            >提交</ElButton
          >
          <ElButton :disabled="saving" @click="kind = undefined">取消</ElButton>
        </div>
      </ElForm>
    </ElCard>

    <div class="actions modes">
      <ElRadioGroup v-model="mode" @change="changeMode">
        <ElRadioButton v-if="!selected" value="due">到期待处置</ElRadioButton>
        <ElRadioButton value="open">办理中</ElRadioButton>
        <ElRadioButton value="closed">已办清单</ElRadioButton>
      </ElRadioGroup>
      <ElButton :disabled="saving" @click="load(offset)">刷新</ElButton>
      <ElButton
        v-if="canExport"
        :loading="exporting"
        :disabled="!items.length"
        @click="exportManifest"
        >导出本页清单</ElButton
      >
    </div>
    <ElEmpty v-if="!items.length && !loading && !failed" description="当前没有可办理或查看的记录" />

    <article v-for="item in items" :key="record(item) ? item.id : item.version_id" class="entry">
      <div class="actions">
        <strong
          >{{ item.title }} · 第
          {{ record(item) ? item.snapshot.version_no : item.version_no }} 版</strong
        >
        <ElTag v-if="item.is_held" type="warning">暂停处置</ElTag>
        <ElButton
          v-if="!selected || !record(item)"
          link
          type="primary"
          @click="openVersion(item.version_id)"
          >办理详情</ElButton
        >
      </div>
      <template v-if="record(item)">
        <dl class="metadata">
          <dt>类型与状态</dt>
          <dd>{{ kindLabels[item.kind] }} · {{ statusLabels[item.status] }}</dd>
          <dt>依据</dt>
          <dd>{{ item.basis }}</dd>
          <dt>原因</dt>
          <dd>{{ item.reason }}</dd>
          <template v-if="item.snapshot.policy_due_on"
            ><dt>制度届满日</dt>
            <dd>{{ item.snapshot.policy_due_on }}</dd></template
          >
          <template v-if="item.snapshot.destination"
            ><dt>接收方</dt>
            <dd>{{ item.snapshot.destination }}</dd></template
          >
          <template v-if="item.snapshot.paper_destination"
            ><dt>纸件移交</dt>
            <dd>
              {{ item.snapshot.paper_from }} 至 {{ item.snapshot.paper_destination }}
            </dd></template
          >
          <template v-if="item.snapshot.sha256"
            ><dt>原件校验值</dt>
            <dd>{{ item.snapshot.sha256 }}</dd></template
          >
        </dl>
        <details v-if="item.history.length">
          <summary>处理记录</summary>
          <ul class="history">
            <li v-for="event in item.history" :key="event.at">
              {{ actionLabel(event.action, item.kind) }} · 人员 {{ event.actor_id }} ·
              {{ dateTime(event.at) }} · {{ event.note }}
            </li>
          </ul>
        </details>
        <div v-if="item.actions.length" class="actions">
          <ElButton
            v-for="action in item.actions"
            :key="action"
            @click="startAction(item, action)"
            >{{ actionLabel(action, item.kind) }}</ElButton
          >
        </div>
        <ElForm
          v-if="pending?.item.id === item.id"
          label-position="top"
          @submit.prevent="applyAction"
        >
          <ElFormItem :label="actionField">
            <ElInput v-model="actionNote" type="textarea" maxlength="250" />
          </ElFormItem>
          <div class="actions">
            <ElButton
              native-type="submit"
              type="primary"
              :disabled="!actionNote.trim()"
              :loading="saving"
              >确认</ElButton
            >
            <ElButton :disabled="saving" @click="pending = undefined">取消</ElButton>
          </div>
        </ElForm>
      </template>
      <dl v-else class="metadata">
        <dt>参考届满日</dt>
        <dd>{{ item.due_on }}</dd>
        <template v-if="item.has_pending"
          ><dt>进度</dt>
          <dd>已登记处置</dd></template
        >
      </dl>
    </article>
    <div v-if="offset || more" class="actions">
      <ElButton :disabled="!offset" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { request } from "@utils";
import { api, newKey } from "./intake";

const props = defineProps<{ versionId?: number; canExport?: boolean }>();
const emit = defineEmits<{ changed: [withdrawnVersionId?: number] }>();
const path = "/archive-dispositions";
type Mode = "due" | "open" | "closed";
type Kind = "destroy" | "transfer" | "hold";
type Action = "approve" | "reject" | "cancel" | "complete" | "release";
type State = "pending" | "approved" | "completed" | "rejected" | "cancelled" | "held" | "released";
type Candidate = {
  version_id: number;
  title: string;
  version_no: number;
  due_on: string | null;
  is_held: boolean;
  has_pending: boolean;
};
type Details = Candidate & {
  can_destroy: boolean;
  can_transfer: boolean;
  can_hold: boolean;
  is_protected: boolean;
  paper_location: string | null;
  custodian: string | null;
};
type Case = Pick<Candidate, "version_id" | "title" | "is_held"> & {
  id: number;
  kind: Kind;
  status: State;
  revision: number;
  reason: string;
  basis: string;
  actions: Action[];
  snapshot: {
    version_no: number;
    sha256?: string;
    policy_due_on?: string;
    destination?: string;
    paper_from?: string;
    paper_destination?: string;
  };
  history: Array<{ action: Action; actor_id: number; note: string; at: string }>;
};
type Item = Candidate | Case;
type Person = { id: number; name: string; username: string };
function record(item: Item): item is Case {
  return "id" in item;
}

const kindLabels = { destroy: "销毁处置", transfer: "正式档案移交", hold: "暂停处置" };
const statusLabels = {
  pending: "待审批",
  approved: "已批准",
  completed: "已登记执行",
  rejected: "已拒绝",
  cancelled: "已撤回",
  held: "暂停中",
  released: "已解除",
};
function actionLabel(action: Action, type: Kind) {
  return {
    approve: "批准",
    reject: "拒绝",
    cancel: "撤回",
    release: "解除暂停",
    complete: type === "destroy" ? "登记销毁执行" : "确认接收",
  }[action];
}
function dateTime(value: string) {
  return new Date(value).toLocaleString("zh-CN");
}

const mode = ref<Mode>(props.versionId ? "open" : "due");
const selected = ref(props.versionId);
const details = ref<Details>();
const items = ref<Item[]>([]);
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
const saving = ref(false);
const exporting = ref(false);
const kind = ref<Kind>();
const basis = ref("");
const policyDue = ref<string>();
const destination = ref("");
const paperDestination = ref("");
const reviewerId = ref<number>();
const reason = ref("");
const people = ref<Person[]>([]);
const peopleAfter = ref<number | null>(null);
const peopleLoading = ref(false);
const keyword = ref("");
const requestKey = ref("");
const pending = ref<{ item: Case; action: Action }>();
const actionNote = ref("");
const actionField = computed(() => {
  if (pending.value?.action === "complete")
    return pending.value.item.kind === "destroy"
      ? "签署的销毁执行凭据编号"
      : "档案移交签收凭据编号";
  return pending.value?.action === "release" ? "解除暂停的批准凭据编号" : "审批或撤回说明";
});
const ready = computed(
  () =>
    !!(
      kind.value &&
      basis.value.trim() &&
      reason.value.trim() &&
      reviewerId.value &&
      (kind.value !== "destroy" || policyDue.value) &&
      (kind.value !== "transfer" || destination.value.trim())
    )
);

function versionPath(id: number) {
  return "/archive-versions/" + id + "/disposition";
}
let loadSequence = 0;
async function load(page: number) {
  const sequence = ++loadSequence;
  const id = selected.value;
  failed.value = false;
  loading.value = true;
  try {
    const [data, version] = await Promise.all([
      api<{ items: Item[]; has_more: boolean }>(path, {
        params: { mode: mode.value, offset: page, version_id: id },
      }),
      id ? api<Details>(versionPath(id)) : undefined,
    ]);
    if (sequence !== loadSequence) return;
    items.value = data.items;
    details.value = version;
    more.value = data.has_more;
    offset.value = page;
  } catch {
    if (sequence === loadSequence) {
      failed.value = true;
      items.value = [];
      details.value = undefined;
    }
  } finally {
    if (sequence === loadSequence) loading.value = false;
  }
}
function changeMode() {
  kind.value = undefined;
  pending.value = undefined;
  void load(0);
}
function openVersion(id: number) {
  selected.value = id;
  details.value = undefined;
  mode.value = "open";
  changeMode();
}
function back() {
  selected.value = undefined;
  details.value = undefined;
  mode.value = "due";
  changeMode();
}
function start(value: Kind) {
  pending.value = undefined;
  kind.value = value;
  basis.value = reason.value = destination.value = paperDestination.value = keyword.value = "";
  policyDue.value = value === "destroy" ? (details.value?.due_on ?? undefined) : undefined;
  reviewerId.value = undefined;
  people.value = [];
  peopleAfter.value = null;
  requestKey.value = newKey();
  void loadPeople(0);
}
function searchPeople(value: string) {
  keyword.value = value.trim().slice(0, 64);
  void loadPeople(0);
}
async function loadPeople(after: number) {
  if (!selected.value) return;
  const id = selected.value;
  const term = keyword.value;
  const key = requestKey.value;
  peopleLoading.value = true;
  try {
    const result = await api<{ items: Person[]; after: number | null }>(
      versionPath(id) + "/reviewers",
      { params: { keyword: term, after } }
    );
    if (term !== keyword.value || id !== selected.value || key !== requestKey.value) return;
    people.value = after ? [...people.value, ...result.items] : result.items;
    peopleAfter.value = result.after;
  } finally {
    peopleLoading.value = false;
  }
}
async function perform(save: () => Promise<unknown>, withdrawnVersionId?: number) {
  if (saving.value) return;
  saving.value = true;
  try {
    await save();
    kind.value = undefined;
    pending.value = undefined;
    ElMessage.success("已登记");
    emit("changed", withdrawnVersionId);
    await load(offset.value);
  } catch {
    // The request client displays the server validation message.
  } finally {
    saving.value = false;
  }
}
function submit() {
  if (!selected.value || !kind.value || !ready.value) return;
  const data = {
    kind: kind.value,
    reviewer_id: reviewerId.value,
    basis: basis.value.trim(),
    reason: reason.value.trim(),
    policy_due_on: kind.value === "destroy" ? policyDue.value : undefined,
    destination: kind.value === "transfer" ? destination.value.trim() : undefined,
    paper_destination:
      kind.value === "transfer" ? paperDestination.value.trim() || undefined : undefined,
  };
  const url = versionPath(selected.value);
  void perform(() =>
    api(url, { method: "post", headers: { "Idempotency-Key": requestKey.value }, data })
  );
}
function startAction(item: Case, action: Action) {
  kind.value = undefined;
  pending.value = { item, action };
  actionNote.value = "";
}
function applyAction() {
  if (!pending.value || !actionNote.value.trim()) return;
  const { item, action } = pending.value;
  void perform(
    () =>
      api(path + "/" + item.id + "/actions", {
        method: "post",
        data: { action, revision: item.revision, note: actionNote.value.trim() },
      }),
    item.kind === "destroy" && action === "complete" ? item.version_id : undefined
  );
}
async function exportManifest() {
  const params = { mode: mode.value, offset: offset.value, version_id: selected.value };
  exporting.value = true;
  try {
    const { value } = await ElMessageBox.prompt("填写导出用途", "导出处置清单", {
      confirmButtonText: "导出",
      cancelButtonText: "取消",
      inputValidator: (value: string) =>
        (value?.trim().length > 0 && value.trim().length <= 250) || "请输入 1 至 250 字的用途",
    });
    const result = await request<Blob>({
      url: "/hospital" + path + "/manifest",
      method: "post",
      responseType: "blob",
      params,
      data: { purpose: value.trim() },
    });
    const href = URL.createObjectURL(result.data);
    const link = document.createElement("a");
    link.href = href;
    link.download = "archive-disposition-" + params.mode + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 30_000);
  } catch {
    // The request client displays the download error.
  } finally {
    exporting.value = false;
  }
}
onMounted(() => load(0));
</script>

<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.actions :deep(.el-button) {
  margin: 0;
}
.modes,
.entry {
  margin-top: 14px;
}
.entry {
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  padding: 12px;
}
.metadata {
  display: grid;
  grid-template-columns: minmax(80px, 125px) minmax(0, 1fr);
  gap: 8px 10px;
}
.metadata dt {
  color: var(--el-text-color-secondary);
}
.metadata dd,
.history li {
  margin: 0;
  overflow-wrap: anywhere;
}
.history {
  padding-inline-start: 18px;
}
</style>
