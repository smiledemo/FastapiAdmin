<template>
  <section class="delivery">
    <div class="actions">
      <ElButton v-if="canPreview" :loading="previewing" @click="preview">带水印预览</ElButton>
      <ElButton
        v-if="canDownload"
        type="primary"
        :loading="downloading"
        @click="downloadWithWatermark"
        >下载带水印副本</ElButton
      >
      <ElButton v-if="canDownload" @click="showRequest">申请无水印下载</ElButton>
    </div>
    <p v-if="canDownload">PDF、图片和 Office 转换版默认带水印。领取原格式须经过审批。</p>
    <ElForm v-if="requesting" label-position="top" :disabled="saving" @submit.prevent="sendRequest">
      <ElFormItem label="下载用途"
        ><ElInput v-model="purpose" type="textarea" maxlength="250"
      /></ElFormItem>
      <ElFormItem label="查找审批人">
        <div class="actions">
          <ElInput
            v-model="keyword"
            placeholder="姓名或账号"
            maxlength="64"
            @keyup.enter.prevent="findReviewers(0)"
          />
          <ElButton :loading="finding" @click="findReviewers(0)">查找</ElButton>
          <ElButton v-if="after !== null" :disabled="finding" @click="findReviewers(after)"
            >加载更多</ElButton
          >
        </div>
      </ElFormItem>
      <ElFormItem label="指定审批人">
        <ElSelect v-model="reviewer" filterable placeholder="选择审批人">
          <ElOption
            v-for="person in reviewers"
            :key="person.id"
            :value="person.id"
            :label="person.name + '（' + person.username + '）'"
          />
        </ElSelect>
      </ElFormItem>
      <p v-if="!finding && !reviewers.length">
        当前范围内没有可选审批人，可调整搜索条件或联系医院权限管理员。
      </p>
      <div class="actions">
        <ElFormItem label="申请有效期（小时）"
          ><ElInputNumber v-model="hours" :min="1" :max="168" step-strict
        /></ElFormItem>
        <ElFormItem label="申请领取次数"
          ><ElInputNumber v-model="uses" :min="1" :max="10" step-strict
        /></ElFormItem>
      </div>
      <div class="actions">
        <ElButton
          type="primary"
          native-type="submit"
          :loading="saving"
          :disabled="!purpose.trim() || !reviewer || !hours || !uses"
          >提交申请</ElButton
        >
        <ElButton @click="requesting = false">取消</ElButton>
      </div>
    </ElForm>

    <template v-if="canDownload">
      <div class="actions">
        <h3>我的无水印申请</h3>
        <ElButton link :loading="loading" @click="load(0)">刷新</ElButton>
      </div>
      <p v-if="failed" role="alert">申请记录加载失败，可刷新重试。</p>
      <p v-else-if="!requests.length && !loading">暂无该版本的无水印申请。</p>
      <ul v-else class="entries">
        <li v-for="row in requests" :key="row.id">
          <strong>{{ exemptionLabels[row.status] }} · {{ row.purpose }}</strong>
          <p v-if="row.expires_at">
            有效至 {{ formatArchiveTime(row.expires_at) }} · 剩余 {{ row.remaining }} 次
          </p>
          <p v-else-if="row.status === 'pending'">
            审批期限 {{ formatArchiveTime(row.review_until) }}
          </p>
          <div class="actions">
            <ElButton v-if="row.status === 'pending'" link :disabled="busy" @click="withdraw(row)"
              >撤回</ElButton
            >
            <ElButton
              v-if="row.status === 'approved' || claimKeys.has(row.id)"
              type="primary"
              :loading="busy"
              @click="claim(row)"
            >
              {{ claimKeys.has(row.id) ? "查询上次领取结果" : "领取原格式" }}
            </ElButton>
          </div>
        </li>
      </ul>
      <div class="actions">
        <ElButton v-if="offset > 0" :disabled="loading" @click="load(offset - 50)">上一页</ElButton>
        <ElButton v-if="requests.length === 50" :disabled="loading" @click="load(offset + 50)"
          >下一页</ElButton
        >
      </div>
    </template>

    <ElDialog
      v-model="previewOpen"
      append-to-body
      title="带水印预览"
      width="min(94vw, 900px)"
      @closed="clearPreview"
    >
      <iframe
        v-if="previewUrl && previewType === 'application/pdf'"
        :src="previewUrl + '#toolbar=0'"
        title="带水印 PDF"
        class="preview-pdf"
      />
      <img v-else-if="previewUrl" :src="previewUrl" alt="带水印档案" class="preview-image" />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { request } from "@utils";
import { api, newKey } from "./intake";
import { exemptionLabels, formatArchiveTime, type Exemption } from "./watermark";

type Reviewer = { id: number; name: string; username: string };
const props = defineProps<{
  resourceId: number;
  canPreview: boolean;
  canDownload: boolean;
  exemptionId?: number;
}>();
const endpoint = `/resources/${props.resourceId}`;
const requestsPath = endpoint + "/watermark-exemptions";
const requests = ref<Exemption[]>([]);
const reviewers = ref<Reviewer[]>([]);
const keyword = ref("");
const after = ref<number | null>(null);
const reviewer = ref<number>();
const purpose = ref("");
const hours = ref(24);
const uses = ref(1);
const offset = ref(0);
const loading = ref(false);
const failed = ref(false);
const finding = ref(false);
const requesting = ref(false);
const saving = ref(false);
const downloading = ref(false);
const busy = ref(false);
const previewing = ref(false);
const previewOpen = ref(false);
const previewUrl = ref("");
const previewType = ref("");
const claimKeys = reactive(new Map<number, string>());
const extensions: Record<string, string> = {
  "application/pdf": "pdf",
  "image/jpeg": "jpg",
  "image/png": "png",
  "image/webp": "webp",
  "text/plain": "txt",
  "application/msword": "doc",
  "application/vnd.ms-excel": "xls",
  "application/vnd.ms-powerpoint": "ppt",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
};
let submitKey: { payload: string; key: string } | undefined;
let disposed = false;

async function load(page: number) {
  if (!props.canDownload || loading.value || disposed) return;
  loading.value = true;
  failed.value = false;
  try {
    requests.value = await api<Exemption[]>(requestsPath, {
      params: { offset: page, exemption_id: props.exemptionId },
    });
    offset.value = page;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function findReviewers(cursor: number) {
  if (finding.value) return;
  finding.value = true;
  try {
    const result = await api<{ items: Reviewer[]; after: number | null }>(
      requestsPath + "/reviewers",
      {
        params: { after: cursor, keyword: keyword.value.trim() },
      }
    );
    reviewers.value = cursor ? [...reviewers.value, ...result.items] : result.items;
    if (!reviewers.value.some((item) => item.id === reviewer.value)) reviewer.value = undefined;
    after.value = result.after;
  } catch {
    // The request client shows the error.
  } finally {
    finding.value = false;
  }
}

function showRequest() {
  requesting.value = true;
  void findReviewers(0);
}

async function sendRequest() {
  if (saving.value || !purpose.value.trim() || !reviewer.value || !hours.value || !uses.value)
    return;
  const data = {
    purpose: purpose.value.trim(),
    reviewer_id: reviewer.value,
    hours: hours.value,
    uses: uses.value,
  };
  const payload = JSON.stringify(data);
  if (submitKey?.payload !== payload) submitKey = { payload, key: newKey() };
  saving.value = true;
  try {
    await api(requestsPath, {
      method: "post",
      data,
      headers: { "Idempotency-Key": submitKey.key },
    });
    requesting.value = false;
    submitKey = undefined;
    purpose.value = "";
    ElMessage.success("无水印申请已提交");
    await load(0);
  } catch {
    // Retain the submission key if the reply is lost.
  } finally {
    saving.value = false;
  }
}

async function withdraw(row: Exemption) {
  if (busy.value) return;
  const reason = await ElMessageBox.prompt("请输入撤回原因", "撤回无水印申请", {
    inputValidator: (value) =>
      Boolean(value?.trim() && value.trim().length <= 250) || "请输入 1 至 250 个字符",
  }).catch(() => null);
  if (!reason || busy.value) return;
  busy.value = true;
  try {
    await api(`/archive-watermark-exemptions/${row.id}/decisions`, {
      method: "post",
      data: { decision: "withdraw", revision: row.revision, reason: reason.value.trim() },
      headers: { "Idempotency-Key": newKey() },
    });
    ElMessage.success("申请已撤回");
  } catch {
    // The request client shows the error.
  } finally {
    await load(offset.value);
    busy.value = false;
  }
}

function clearPreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
}

async function preview() {
  if (previewing.value) return;
  previewing.value = true;
  try {
    const response = await request<Blob>({
      url: "/hospital" + endpoint + "/preview",
      responseType: "blob",
      timeout: 120_000,
    });
    if (disposed) return;
    clearPreview();
    previewType.value = response.data.type;
    previewUrl.value = URL.createObjectURL(response.data);
    previewOpen.value = true;
  } catch {
    // The request client shows the error.
  } finally {
    previewing.value = false;
  }
}

function saveFile(blob: Blob, disposition: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  const extension = extensions[blob.type.split(";")[0] || ""] || "bin";
  link.download =
    disposition.match(/filename="([^"]+)"/)?.[1] || `archive-${props.resourceId}.${extension}`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

async function downloadFile(purpose: string, approvalId?: number, key?: string) {
  const response = await request<Blob>({
    url: "/hospital" + endpoint + "/downloads",
    method: "post",
    responseType: "blob",
    timeout: 120_000,
    data: { purpose, approval_id: approvalId },
    headers: key ? { "Idempotency-Key": key } : undefined,
  });
  const disposition = String(response.headers["content-disposition"] || "");
  if (response.data.type.startsWith("application/json")) {
    const receipt = JSON.parse(await response.data.text()) as { data?: { trace?: string } };
    ElMessage.info(
      receipt.data?.trace ? "该请求已领取，追踪编号 " + receipt.data.trace : "本次未返回文件"
    );
    return;
  }
  saveFile(response.data, disposition);
}

async function downloadWithWatermark() {
  if (downloading.value) return;
  const result = await ElMessageBox.prompt("请输入下载用途", "下载带水印副本", {
    inputValidator: (value) =>
      Boolean(value?.trim() && value.trim().length <= 250) || "请输入 1 至 250 个字符",
  }).catch(() => null);
  if (!result || downloading.value) return;
  downloading.value = true;
  try {
    await downloadFile(result.value.trim());
  } catch {
    // The request client shows the error.
  } finally {
    downloading.value = false;
  }
}

async function claim(row: Exemption) {
  if (busy.value) return;
  let key = claimKeys.get(row.id);
  if (!key) {
    const confirmed = await ElMessageBox.confirm(
      "确认按已批准的用途领取原格式文件，本次将使用一次额度。",
      "领取原格式"
    ).catch(() => false);
    if (!confirmed || busy.value) return;
    key = newKey();
    claimKeys.set(row.id, key);
  }
  busy.value = true;
  try {
    await downloadFile(row.purpose, row.id, key);
    claimKeys.delete(row.id);
  } catch {
    // The saved key lets a retry check whether delivery was already committed.
  } finally {
    await load(offset.value);
    busy.value = false;
  }
}

onMounted(() => void load(0));
onBeforeUnmount(() => {
  disposed = true;
  clearPreview();
});
</script>

<style scoped>
.delivery,
.entries {
  display: grid;
  gap: 0.65rem;
}
.delivery h3,
.delivery p {
  margin: 0;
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
.actions > :deep(.el-input) {
  width: min(100%, 13rem);
}
.entries {
  margin: 0;
  padding: 0;
  list-style: none;
}
.entries li {
  display: grid;
  gap: 0.35rem;
  padding: 0 0 0.5rem;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.preview-pdf {
  width: 100%;
  height: 70vh;
  border: 0;
}
.preview-image {
  display: block;
  max-width: 100%;
  max-height: 72vh;
  margin: auto;
}
</style>
