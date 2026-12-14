<template>
  <section v-loading="loading" aria-label="采集只读授权">
    <div class="actions">
      <ElButton v-if="permissions?.request" type="primary" @click="openRequest"
        >申请只读授权</ElButton
      >
      <ElButton @click="load()">刷新</ElButton>
    </div>
    <ElTable :data="records" row-key="id" empty-text="暂无只读授权记录">
      <ElTableColumn type="expand">
        <template #default="{ row }">
          <ElDescriptions :column="2" border>
            <ElDescriptionsItem label="接口确认版本">{{ row.source_revision }}</ElDescriptionsItem>
            <ElDescriptionsItem label="读取对象编号">{{ row.terms.target_ref }}</ElDescriptionsItem>
            <ElDescriptionsItem label="服务窗口">{{ row.terms.service_window }}</ElDescriptionsItem>
            <ElDescriptionsItem label="授权字段">{{
              row.terms.fields.join("、")
            }}</ElDescriptionsItem>
            <ElDescriptionsItem label="凭据别名">{{
              row.terms.credential_ref || "—"
            }}</ElDescriptionsItem>
            <ElDescriptionsItem label="网络隔离凭据">{{
              row.terms.network_ref || "—"
            }}</ElDescriptionsItem>
            <ElDescriptionsItem label="院方授权核查凭据">{{
              row.evidence_ref || "—"
            }}</ElDescriptionsItem>
            <ElDescriptionsItem label="读取限制">
              {{ row.terms.timeout_seconds }} 秒超时，每次最多
              {{ row.terms.max_rows_per_request }} 行， 最短间隔
              {{ row.terms.min_interval_seconds }} 秒
            </ElDescriptionsItem>
            <ElDescriptionsItem label="申请原因">{{ row.terms.reason }}</ElDescriptionsItem>
            <ElDescriptionsItem label="最近办理说明">{{ row.note || "—" }}</ElDescriptionsItem>
          </ElDescriptions>
        </template>
      </ElTableColumn>
      <ElTableColumn label="接口" min-width="180">
        <template #default="{ row }">{{ row.interface_code }} · {{ row.interface_title }}</template>
      </ElTableColumn>
      <ElTableColumn label="当前状态" width="120">
        <template #default="{ row }">{{ statusLabel[row.effective_status as Status] }}</template>
      </ElTableColumn>
      <ElTableColumn label="授权时段（本地时间）" min-width="285">
        <template #default="{ row }"
          >{{ formatTime(row.starts_at) }} 至 {{ formatTime(row.ends_at) }}</template
        >
      </ElTableColumn>
      <ElTableColumn label="操作" min-width="195">
        <template #default="{ row }">
          <ElButton
            v-if="canReview(row) && row.effective_status === 'pending'"
            :disabled="busy"
            link
            type="primary"
            @click="act(row, 'approve')"
            >通过</ElButton
          >
          <ElButton v-if="canReview(row)" :disabled="busy" link @click="act(row, 'reject')"
            >驳回</ElButton
          >
          <ElButton
            v-if="
              permissions?.request &&
              row.status === 'pending' &&
              permissions.user_id === row.submitted_by
            "
            :disabled="busy"
            link
            @click="act(row, 'withdraw')"
            >撤回</ElButton
          >
          <ElButton
            v-if="
              permissions?.review && row.status === 'approved' && row.effective_status !== 'expired'
            "
            :disabled="busy"
            link
            type="danger"
            @click="act(row, 'revoke')"
            >撤销</ElButton
          >
        </template>
      </ElTableColumn>
    </ElTable>
    <div class="actions pagination">
      <ElButton :disabled="offset === 0 || loading" @click="load(offset - pageSize)"
        >上一页</ElButton
      >
      <ElButton :disabled="!hasMore || loading" @click="load(offset + pageSize)">下一页</ElButton>
    </div>

    <ElDialog v-model="requestOpen" title="申请采集只读授权" width="min(660px, 94vw)">
      <ElForm label-position="top" @submit.prevent="submit">
        <ElFormItem label="已确认接口" required>
          <ElSelect
            v-model="sourceId"
            filterable
            remote
            clearable
            :remote-method="search"
            :loading="sourcesLoading"
            placeholder="搜索接口编码或名称"
            no-data-text="暂无符合条件的已确认接口"
            @change="selectSource"
          >
            <ElOption
              v-for="item in sources"
              :key="item.id"
              :label="`${item.code} · ${item.title}`"
              :value="item.id"
            />
          </ElSelect>
          <ElButton v-if="sourcesMore" text :disabled="sourcesLoading" @click="loadSources(true)"
            >更多接口</ElButton
          >
        </ElFormItem>
        <template v-if="source">
          <ElFormItem label="登记的服务窗口">{{ source.service_window }}</ElFormItem>
          <ElFormItem label="授权字段" required>
            <ElSelect v-model="draft.fields" multiple filterable placeholder="选择此次采集所需字段">
              <ElOption
                v-for="name in source.fields"
                :key="name"
                :label="name"
                :value="name"
                :disabled="source.required.includes(name)"
              />
            </ElSelect>
          </ElFormItem>
        </template>
        <ElFormItem label="读取对象编号" required>
          <ElInput
            v-model.trim="draft.target_ref"
            maxlength="120"
            placeholder="如 VIEW-SYNTHETIC-VISITS"
          />
        </ElFormItem>
        <template v-if="source && source.topology !== 'offline_extract'">
          <ElFormItem label="凭据别名" required>
            <ElInput
              v-model.trim="draft.credential_ref"
              maxlength="125"
              placeholder="如 cred:source-readonly"
            />
          </ElFormItem>
          <ElFormItem label="网络隔离凭据编号" required>
            <ElInput v-model.trim="draft.network_ref" maxlength="120" />
          </ElFormItem>
        </template>
        <div class="input-grid">
          <ElFormItem label="开始时间（本地时间）" required>
            <ElDatePicker v-model="draft.starts_at" type="datetime" :clearable="false" />
          </ElFormItem>
          <ElFormItem label="截止时间（本地时间）" required>
            <ElDatePicker v-model="draft.ends_at" type="datetime" />
          </ElFormItem>
          <ElFormItem label="超时（秒）" required
            ><ElInputNumber v-model="draft.timeout_seconds" :min="1" :max="120" :precision="0"
          /></ElFormItem>
          <ElFormItem label="单次读取行数上限" required
            ><ElInputNumber
              v-model="draft.max_rows_per_request"
              :min="1"
              :max="100000"
              :precision="0"
          /></ElFormItem>
          <ElFormItem label="最短间隔（秒）" required
            ><ElInputNumber
              v-model="draft.min_interval_seconds"
              :min="1"
              :max="86400"
              :precision="0"
          /></ElFormItem>
        </div>
        <ElFormItem label="申请原因" required>
          <ElInput v-model.trim="draft.reason" type="textarea" maxlength="250" show-word-limit />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="requestOpen = false">取消</ElButton>
        <ElButton type="primary" :loading="busy" :disabled="!source" @click="submit"
          >提交审批</ElButton
        >
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";

type Action = "approve" | "reject" | "withdraw" | "revoke";
type Status =
  | "pending"
  | "scheduled"
  | "active"
  | "expired"
  | "stale"
  | "rejected"
  | "withdrawn"
  | "revoked";
type Terms = {
  target_ref: string;
  fields: string[];
  credential_ref: string | null;
  network_ref: string | null;
  timeout_seconds: number;
  max_rows_per_request: number;
  min_interval_seconds: number;
  reason: string;
};
type Authorization = {
  id: number;
  status: "pending" | "approved" | "rejected" | "withdrawn" | "revoked";
  effective_status: Status;
  revision: number;
  source_revision: number;
  starts_at: string;
  ends_at: string;
  submitted_by: number;
  evidence_ref: string | null;
  note: string | null;
  terms: Terms;
};
type Source = {
  id: number;
  code: string;
  title: string;
  revision: number;
  fields: string[];
  required: string[];
  topology: string;
  service_window: string;
};
type Page<T> = { items: T[]; has_more: boolean };
type Permissions = { request: boolean; review: boolean; user_id: number };

const path = "/integration/read-authorizations";
const pageSize = 50;
const statusLabel: Record<Status, string> = {
  pending: "待审批",
  scheduled: "待生效",
  active: "有效",
  expired: "已到期",
  stale: "接口版本已变化",
  rejected: "已驳回",
  withdrawn: "已撤回",
  revoked: "已撤销",
};
const actionLabel: Record<Action, string> = {
  approve: "通过授权",
  reject: "驳回申请",
  withdraw: "撤回申请",
  revoke: "撤销授权",
};
const referencePattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$/;
const credentialPattern = /^cred:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$/;
const loading = ref(false);
const busy = ref(false);
const permissions = ref<Permissions>();
const records = ref<Authorization[]>([]);
const offset = ref(0);
const hasMore = ref(false);
const requestOpen = ref(false);
const sources = ref<Source[]>([]);
const sourcesLoading = ref(false);
const sourcesMore = ref(false);
const sourceId = ref<number>();
const source = ref<Source>();
const keyword = ref("");
let sourceLoad = 0;
const emptyDraft = () => ({
  fields: [] as string[],
  target_ref: "",
  credential_ref: "",
  network_ref: "",
  starts_at: new Date(),
  ends_at: null as Date | null,
  timeout_seconds: 30,
  max_rows_per_request: 1000,
  min_interval_seconds: 60,
  reason: "",
});
const draft = ref(emptyDraft());

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

function canReview(row: Authorization) {
  return (
    permissions.value?.review &&
    row.status === "pending" &&
    permissions.value.user_id !== row.submitted_by
  );
}

async function load(page = offset.value) {
  loading.value = true;
  try {
    permissions.value = await api<Permissions>(path + "/options");
    const result = await api<Page<Authorization>>(path, { params: { offset: page } });
    records.value = result.items;
    offset.value = page;
    hasMore.value = result.has_more;
  } catch {
    records.value = [];
    hasMore.value = false;
  } finally {
    loading.value = false;
  }
}

async function loadSources(append = false) {
  const sequence = ++sourceLoad;
  sourcesLoading.value = true;
  try {
    const result = await api<Page<Source>>(path + "/sources", {
      params: { offset: append ? sources.value.length : 0, keyword: keyword.value },
    });
    if (sequence !== sourceLoad) return;
    sources.value = append ? [...sources.value, ...result.items] : result.items;
    sourcesMore.value = result.has_more;
  } catch {
    if (sequence === sourceLoad) sourcesMore.value = false;
  } finally {
    if (sequence === sourceLoad) sourcesLoading.value = false;
  }
}

function search(value: string) {
  keyword.value = value.slice(0, 120);
  void loadSources();
}

function openRequest() {
  sourceId.value = undefined;
  source.value = undefined;
  sources.value = [];
  draft.value = emptyDraft();
  requestOpen.value = true;
  search("");
}

function selectSource(id: number) {
  source.value = sources.value.find((item) => item.id === id);
  draft.value.fields = [...(source.value?.required ?? [])];
  draft.value.target_ref = "";
  draft.value.credential_ref = "";
  draft.value.network_ref = "";
}

async function submit() {
  const selected = source.value;
  const data = draft.value;
  if (!selected || busy.value) return;
  const online = selected.topology !== "offline_extract";
  if (
    !data.ends_at ||
    data.ends_at <= data.starts_at ||
    data.ends_at <= new Date() ||
    !data.reason
  ) {
    ElMessage.warning("请填写申请原因和有效的授权时段");
    return;
  }
  if (
    !referencePattern.test(data.target_ref) ||
    (online &&
      (!credentialPattern.test(data.credential_ref) || !referencePattern.test(data.network_ref)))
  ) {
    ElMessage.warning("请填写有效的读取对象编号、凭据别名和网络隔离凭据编号");
    return;
  }
  busy.value = true;
  try {
    await api(path, {
      method: "POST",
      data: {
        ...data,
        interface_id: selected.id,
        source_revision: selected.revision,
        credential_ref: online ? data.credential_ref : null,
        network_ref: online ? data.network_ref : null,
        starts_at: data.starts_at.toISOString(),
        ends_at: data.ends_at.toISOString(),
      },
    });
    requestOpen.value = false;
    ElMessage.success("已提交只读授权申请");
    await load(0);
  } catch {
    // The shared API client displays the failure and preserves the form.
  } finally {
    busy.value = false;
  }
}

async function act(row: Authorization, action: Action) {
  busy.value = true;
  try {
    let evidence_ref: string | undefined;
    if (action === "approve") {
      const evidence = await ElMessageBox.prompt(
        "填写院方签认及只读权限核查凭据编号",
        actionLabel[action],
        {
          inputValidator: (value) =>
            referencePattern.test(value?.trim() ?? "") || "请填写有效的凭据编号",
        }
      ).catch(() => null);
      if (!evidence) return;
      evidence_ref = evidence.value.trim();
    }
    const reason = await actionReason(actionLabel[action], "填写办理说明", 250);
    if (!reason) return;
    await api(path + `/${row.id}/actions`, {
      method: "POST",
      data: { action, revision: row.revision, reason, evidence_ref },
    });
    ElMessage.success(actionLabel[action] + "成功");
    await load();
  } catch {
    // The shared API client displays the failure.
  } finally {
    busy.value = false;
  }
}

onMounted(() => load());
</script>

<style scoped>
.actions {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.pagination {
  margin-top: 12px;
}

.input-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 0 16px;
}
</style>
