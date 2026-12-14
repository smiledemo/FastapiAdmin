<template>
  <section v-loading="busy" class="effective-panel">
    <div class="effective-grid">
      <ElFormItem label="发布组合及执行范围">
        <ElSelect v-model="selected" clearable :disabled="busy" @change="selectBundle">
          <ElOption
            v-for="bundle in bundles"
            :key="bundle.id"
            :value="bundle.id"
            :label="bundleLabel(bundle)"
          />
        </ElSelect>
      </ElFormItem>
      <div class="effective-actions">
        <ElButton v-if="moreBundles" :disabled="busy" @click="loadBundles">更多组合</ElButton>
        <ElButton v-if="target" :disabled="busy" @click="refreshHistory(0)">刷新执行历史</ElButton>
      </div>
    </div>

    <template v-if="target">
      <ElForm label-position="top" :disabled="busy" @submit.prevent="resolve">
        <div class="effective-grid">
          <ElFormItem label="业务日期">
            <ElDatePicker v-model="businessOn" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem label="查询时点（北京时间，可选）">
            <ElDatePicker v-model="queryAt" type="datetime" value-format="YYYY-MM-DD[T]HH:mm:ss" />
          </ElFormItem>
        </div>
        <ElButton type="primary" native-type="submit" :disabled="!businessOn || busy">
          查询生效版本
        </ElButton>
      </ElForm>
      <p v-if="resolved" aria-live="polite">
        {{ resolutionLabels[resolved.status] }}
        <template v-if="resolved.bundle">
          · {{ resolved.bundle.code }} {{ resolved.bundle.version }} · #{{ resolved.bundle.id }}
        </template>
        · {{ resolved.business_on }} · {{ formatTime(resolved.execution_at) }}
      </p>
      <details v-if="timeline?.can_manage">
        <summary>登记发布、回退或停用</summary>
        <ElForm label-position="top" :disabled="busy" @submit.prevent="save">
          <div class="effective-grid">
            <ElFormItem label="操作">
              <ElSelect v-model="action">
                <ElOption label="发布" value="publish" />
                <ElOption label="回退至所选版本" value="rollback" />
                <ElOption label="停用所选版本" value="disable" />
              </ElSelect>
            </ElFormItem>
            <ElFormItem v-if="action === 'publish'" label="试算记录编号">
              <ElInputNumber v-model="trialId" :min="1" :precision="0" :controls="false" />
            </ElFormItem>
            <ElFormItem label="业务起始日期">
              <ElDatePicker v-model="from" value-format="YYYY-MM-DD" />
            </ElFormItem>
            <ElFormItem label="业务结束日期（含当日，可选）">
              <ElDatePicker v-model="until" value-format="YYYY-MM-DD" />
            </ElFormItem>
            <ElFormItem label="院内执行时间（北京时间，留空立即执行）">
              <ElDatePicker
                v-model="executeAt"
                type="datetime"
                value-format="YYYY-MM-DD[T]HH:mm:ss"
              />
            </ElFormItem>
            <ElFormItem label="影响核对或办理凭据编号">
              <ElInput v-model="evidence" maxlength="120" />
            </ElFormItem>
          </div>
          <ElFormItem label="办理原因">
            <ElInput v-model="reason" maxlength="250" />
          </ElFormItem>
          <div class="effective-actions">
            <ElButton type="primary" native-type="submit" :disabled="!valid || busy">
              保存生效操作
            </ElButton>
            <span v-if="savedRevision" role="status">已保存修订 {{ savedRevision }}</span>
          </div>
        </ElForm>
      </details>
      <section v-if="timeline">
        <h3>执行历史</h3>
        <p v-if="!timeline.items.length">该范围暂无生效操作。</p>
        <ElTable v-else :data="timeline.items" max-height="310">
          <ElTableColumn prop="revision" label="修订" width="75" />
          <ElTableColumn label="操作" width="80">
            <template #default="{ row }">{{ actionLabels[row.action] }}</template>
          </ElTableColumn>
          <ElTableColumn prop="bundle_id" label="组合编号" width="100" />
          <ElTableColumn label="业务期间" min-width="200">
            <template #default="{ row }"
              >{{ row.data_from }} 至 {{ row.data_until || "长期" }}</template
            >
          </ElTableColumn>
          <ElTableColumn label="院内执行时间" min-width="165">
            <template #default="{ row }">{{ formatTime(row.execution_at) }}</template>
          </ElTableColumn>
          <ElTableColumn prop="evidence_ref" label="凭据" min-width="130" />
          <ElTableColumn prop="reason" label="原因" min-width="170" />
        </ElTable>
        <div v-if="offset || timeline.has_more" class="effective-actions">
          <ElButton :disabled="busy || !offset" @click="refreshHistory(offset - 50)"
            >上一页</ElButton
          >
          <ElButton :disabled="busy || !timeline.has_more" @click="refreshHistory(offset + 50)"
            >下一页</ElButton
          >
        </div>
      </section>
    </template>
    <p v-if="failed" role="alert">{{ failed }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";

type Bundle = {
  id: number;
  dataset_id: number;
  scope_code: string;
  code: string;
  version: string;
  sha256: string;
};
type Action = "publish" | "rollback" | "disable";
type Event = {
  revision: number;
  action: Action;
  bundle_id: number;
  data_from: string;
  data_until: string | null;
  execution_at: string;
  evidence_ref: string;
  reason: string;
};
type History = { revision: number; can_manage: boolean; items: Event[]; has_more: boolean };
type Resolution = {
  status: "selected" | "unconfigured" | "disabled";
  business_on: string;
  execution_at: string;
  bundle?: Pick<Bundle, "id" | "code" | "version">;
};

const base = "/integration/standard-release-bundles";
const bundles = ref<Bundle[]>([]);
const moreBundles = ref(false);
const selected = ref<number>();
const target = computed(() => bundles.value.find((item) => item.id === selected.value));
const path = computed(() =>
  target.value
    ? base +
      "/effective/" +
      target.value.dataset_id +
      "/" +
      encodeURIComponent(target.value.scope_code)
    : ""
);
const busy = ref(false);
const failed = ref("");
const timeline = ref<History>();
const resolved = ref<Resolution>();
const offset = ref(0);
const businessOn = ref("");
const queryAt = ref("");
const action = ref<Action>("publish");
const trialId = ref<number>();
const from = ref("");
const until = ref("");
const executeAt = ref("");
const evidence = ref("");
const reason = ref("");
const savedRevision = ref<number>();
let pending: { body: string; key: string } | undefined;

const actionLabels: Record<string, string> = { publish: "发布", rollback: "回退", disable: "停用" };
const resolutionLabels = {
  selected: "已选定版本",
  unconfigured: "该日期没有适用版本",
  disabled: "该日期已停用",
};
const valid = computed(
  () =>
    !!(
      target.value &&
      timeline.value?.can_manage &&
      from.value &&
      evidence.value.trim() &&
      reason.value.trim() &&
      (!until.value || from.value <= until.value) &&
      (action.value !== "publish" || trialId.value)
    )
);

function bundleLabel(item: Bundle) {
  return item.scope_code + " · " + item.code + " " + item.version + " · #" + item.id;
}

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
}

function beijing(value: string) {
  return value ? value + "+08:00" : null;
}

async function perform(message: string, task: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  failed.value = "";
  try {
    await task();
  } catch {
    failed.value = message;
  } finally {
    busy.value = false;
  }
}

function loadBundles() {
  return perform("组合加载失败，请核对查看权限后重试。", async () => {
    const page = await api<{ items: Bundle[]; has_more: boolean }>(base, {
      params: { offset: bundles.value.length },
    });
    bundles.value.push(...page.items);
    moreBundles.value = page.has_more;
  });
}

async function readHistory(pageOffset: number) {
  timeline.value = await api<History>(path.value + "/history", { params: { offset: pageOffset } });
  offset.value = pageOffset;
}

function refreshHistory(pageOffset: number) {
  return perform("执行历史查询失败。", () => readHistory(pageOffset));
}

function selectBundle() {
  resolved.value = undefined;
  timeline.value = undefined;
  savedRevision.value = undefined;
  trialId.value = undefined;
  if (target.value) return refreshHistory(0);
}

async function readResolution() {
  resolved.value = await api<Resolution>(path.value + "/resolve", {
    params: { on: businessOn.value, at: beijing(queryAt.value) },
  });
}

function resolve() {
  if (!path.value || !businessOn.value) return;
  resolved.value = undefined;
  return perform("生效版本查询失败，请核对时间及查看权限。", readResolution);
}

function save() {
  const bundle = target.value;
  if (!bundle || !timeline.value || !valid.value || busy.value) return;
  const data = {
    action: action.value,
    revision: timeline.value.revision,
    bundle_id: bundle.id,
    bundle_sha256: bundle.sha256,
    trial_id: action.value === "publish" ? trialId.value : null,
    data_from: from.value,
    data_until: until.value || null,
    execution_at: beijing(executeAt.value),
    evidence_ref: evidence.value.trim(),
    reason: reason.value.trim(),
  };
  const body = JSON.stringify([path.value, data]);
  if (pending?.body !== body) pending = { body, key: newKey() };
  const key = pending.key;
  return perform("生效操作未完成，请核对审批、试算和日期范围。", async () => {
    savedRevision.value = undefined;
    const event = await api<Event>(path.value + "/actions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    savedRevision.value = event.revision;
    pending = undefined;
    resolved.value = undefined;
    try {
      await readHistory(0);
    } catch {
      timeline.value = undefined;
      failed.value = "生效操作已保存，执行历史刷新失败。";
    }
  });
}

onMounted(loadBundles);
</script>

<style scoped>
.effective-panel {
  display: grid;
  gap: 16px;
}

.effective-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr));
  gap: 0 16px;
}

.effective-grid :deep(.el-select),
.effective-grid :deep(.el-input-number),
.effective-grid :deep(.el-date-editor) {
  width: 100%;
}

.effective-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.effective-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.effective-panel details > form {
  margin-top: 12px;
}
</style>
