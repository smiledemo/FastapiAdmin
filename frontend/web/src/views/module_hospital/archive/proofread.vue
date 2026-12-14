<template>
  <div v-loading="loading" class="proofread">
    <p v-if="loadError" role="alert">识别信息加载失败，请刷新。</p>
    <div v-if="status" class="actions">
      <strong role="status">{{
        status.status === "ready" && status.reviewed_pages === status.page_count
          ? "已完成逐页校对"
          : stateLabels[status.status]
      }}</strong>
      <span v-if="status.status === 'ready'"
        >已校对 {{ status.reviewed_pages }} / {{ status.page_count }}</span
      >
      <ElButton
        v-if="status.can_preview && status.status === 'ready'"
        :loading="previewLoading"
        @click="openPreview"
        >查看受控副本</ElButton
      >
      <ElButton :disabled="loading || working" @click="refresh">刷新状态</ElButton>
    </div>
    <ElButton v-else-if="loadError" @click="refresh">重新加载</ElButton>

    <template v-if="status">
      <p v-if="status.duplicate_original" class="quality">
        同一文件已在可查看的其他档案中登记，请核对是否重复上传。
      </p>
      <div v-if="status.status === 'idle' || status.status === 'failed'">
        <p v-if="status.error_code" role="alert">
          {{ errorLabels[status.error_code] || "识别失败，可以重试。" }}
        </p>
        <div v-if="status.can_start" class="actions">
          <label v-if="status.can_set_expected" class="expected">
            <span>预期页数（选填）</span>
            <ElInputNumber
              v-model="expected"
              :min="1"
              :max="200"
              :step="1"
              step-strict
              :controls="false"
              aria-label="预期页数"
            />
          </label>
          <ElButton type="primary" :loading="working" @click="submit">{{
            status.status === "failed" ? "重试识别" : "开始识别"
          }}</ElButton>
        </div>
        <p v-else>草稿登记 PDF、JPEG、PNG、WebP、DOCX、XLSX、PPTX 或 UTF-8 文本后可发起识别。</p>
      </div>
      <p v-if="status.status === 'queued' || status.status === 'running'">
        可关闭此窗口，Worker 会继续执行。重新进入可查看结果。
      </p>
      <div v-if="status.status === 'ready'" class="pages">
        <p v-for="flag in status.warnings || []" :key="flag" class="quality">
          {{ warningLabels[flag] }}（预期 {{ status.expected_pages }}，实际
          {{ status.page_count }}）
        </p>
        <div class="actions">
          <ElButton
            :disabled="working || pageLoading || pageNumber <= 1"
            @click="selectPage(pageNumber - 1)"
            >上一处</ElButton
          >
          <label class="expected">
            <span>定位</span>
            <ElSelect
              v-model="selectedPage"
              aria-label="选择页码"
              :disabled="working || pageLoading"
              @change="selectPage"
            >
              <ElOption
                v-for="number in status.page_count"
                :key="number"
                :value="number"
                :label="pageOption(number)"
              />
            </ElSelect>
          </label>
          <ElButton
            :disabled="working || pageLoading || pageNumber >= status.page_count"
            @click="selectPage(pageNumber + 1)"
            >下一处</ElButton
          >
          <ElButton :disabled="working || pageLoading" @click="selectPage(pageNumber)"
            >重新加载本页</ElButton
          >
        </div>
        <p v-if="pageError" role="alert">此处识别结果加载失败，可重新加载。</p>
        <article v-if="record && draft" v-loading="pageLoading" class="page">
          <div class="actions">
            <h3>{{ record.page.label }}</h3>
            <span>{{
              record.review ? "已保存第 " + record.review.revision + " 次校对" : "待校对"
            }}</span>
          </div>
          <ul v-if="record.page.warnings.length" class="warnings">
            <li v-for="flag in record.page.warnings" :key="flag">
              {{ warningLabels[flag] || flag
              }}<template v-if="flag === 'duplicate_page' && record.page.duplicate_of"
                >，疑似与第 {{ record.page.duplicate_of }} 页重复</template
              >
            </li>
          </ul>
          <h4>文字片段</h4>
          <p v-if="!record.page.fragments.length">此处无自动识别文字，可在下方补录。</p>
          <div v-for="(item, index) in record.page.fragments" :key="index" class="fragment">
            <label :for="`proof-fragment-${index}`">
              片段 {{ index + 1 }}
              <span v-if="item.confidence !== null" :class="{ quality: item.confidence < 0.8 }">
                · 置信度 {{ Math.round(item.confidence * 100) }}%</span
              >
              <span v-if="item.bbox" class="coordinates"> · {{ boxLabel(item.bbox) }}</span>
            </label>
            <ElInput
              :id="`proof-fragment-${index}`"
              v-model="draft.fragments[index]"
              type="textarea"
              autosize
              maxlength="4000"
              :readonly="!record.can_review || working"
            />
            <p v-if="draft.fragments[index] !== item.text" class="machine">
              识别原文 {{ item.text }}
            </p>
          </div>
          <h4>表格</h4>
          <div class="actions">
            <ElSelect
              v-if="draft.tables.length"
              v-model="tableIndex"
              aria-label="选择表格"
              @change="rowIndex = 0"
            >
              <ElOption
                v-for="(_, index) in draft.tables"
                :key="index"
                :value="index"
                :label="`表格 ${index + 1}`"
              />
            </ElSelect>
            <ElButton
              v-if="record.can_review"
              :disabled="working || draft.tables.length >= 20"
              @click="addTable"
              >补录表格</ElButton
            >
            <span v-if="currentTableBox" class="coordinates">{{ boxLabel(currentTableBox) }}</span>
          </div>
          <div v-if="activeTable" class="table-wrap">
            <table>
              <caption>
                选择行号后编辑单元格
              </caption>
              <tbody>
                <tr
                  v-for="(row, index) in activeTable"
                  :key="index"
                  :class="{ current: rowIndex === index }"
                >
                  <th scope="row">
                    <ElButton
                      size="small"
                      link
                      :aria-label="`选择第 ${index + 1} 行`"
                      @click="rowIndex = index"
                      >{{ index + 1 }}</ElButton
                    >
                  </th>
                  <td v-for="(cell, col) in row" :key="col">{{ cell }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <template v-if="activeTable && activeRow && record.can_review">
            <div class="actions">
              <ElButton
                size="small"
                :disabled="working || activeTable.length >= 200"
                @click="addRow"
                >添加一行</ElButton
              >
              <ElButton
                size="small"
                :disabled="working || activeRow.length >= 50"
                @click="addColumn"
                >添加一列</ElButton
              >
              <ElButton
                size="small"
                :disabled="working || activeTable.length <= 1"
                @click="removeRow"
                >删除选中行</ElButton
              >
            </div>
            <div class="cells">
              <label v-for="(_, col) in activeRow" :key="col"
                >第 {{ rowIndex + 1 }} 行 · 第 {{ col + 1 }} 列
                <ElInput
                  v-model="activeRow[col]"
                  type="textarea"
                  autosize
                  maxlength="4000"
                  :readonly="working"
                />
              </label>
            </div>
          </template>
          <details v-if="record.page.tables.length" class="original-tables">
            <summary>查看识别表格原文</summary>
            <pre>{{
              record.page.tables
                .map((table) => table.rows.map((row) => row.join(" │ ")).join("\n"))
                .join("\n\n")
            }}</pre>
          </details>
          <details v-if="record.review" class="original-tables">
            <summary>校对历史</summary>
            <div class="actions">
              <ElInputNumber
                v-model="historyRevision"
                :min="1"
                :max="record.review.revision"
                step-strict
                aria-label="选择历史修订"
              />
              <ElButton
                :loading="historyLoading"
                :disabled="!historyRevision || pageLoading"
                @click="loadHistory"
              >
                查看该修订
              </ElButton>
            </div>
            <template v-if="history">
              <p>
                第 {{ history.revision }} 次校对 ·
                {{ new Date(history.reviewed_at).toLocaleString() }} · 校对人编号
                {{ history.editor_id }}
              </p>
              <pre>{{ history.fragments.join("\n") }}</pre>
              <pre v-if="history.tables.length">{{
                history.tables
                  .map((table) => table.map((row) => row.join(" │ ")).join("\n"))
                  .join("\n\n")
              }}</pre>
              <p v-if="history.supplement">补录文字 {{ history.supplement }}</p>
              <p v-if="history.note">校对备注 {{ history.note }}</p>
            </template>
          </details>
          <ElForm label-position="top">
            <ElFormItem label="补录文字"
              ><ElInput
                v-model="draft.supplement"
                type="textarea"
                :rows="3"
                maxlength="4000"
                :readonly="!record.can_review || working"
            /></ElFormItem>
            <ElFormItem label="校对备注"
              ><ElInput
                v-model="draft.note"
                type="textarea"
                :rows="2"
                maxlength="500"
                :readonly="!record.can_review || working"
            /></ElFormItem>
          </ElForm>
          <ElButton v-if="record.can_review" type="primary" :loading="working" @click="save"
            >保存本处校对</ElButton
          >
        </article>
      </div>
    </template>
    <ElDialog
      v-model="previewOpen"
      append-to-body
      title="受控副本"
      width="min(94vw, 900px)"
      @closed="clearPreview"
    >
      <img
        v-if="previewType.startsWith('image/')"
        :src="previewUrl"
        alt="档案受控副本"
        class="preview-image"
      />
      <iframe
        v-else-if="previewUrl"
        :src="previewUrl + '#page=' + pageNumber + '&toolbar=0'"
        title="档案 PDF 受控副本"
        class="preview-pdf"
      />
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { request } from "@utils";
import { api } from "./intake";

type Box = [number, number, number, number];
type State = "idle" | "queued" | "running" | "ready" | "failed";
type Summary = {
  status: State;
  attempt?: number;
  reviewed_pages: number;
  page_count: number;
  expected_pages?: number;
  suggested_pages?: number;
  error_code?: string;
  can_start: boolean;
  can_review: boolean;
  can_preview: boolean;
  can_set_expected: boolean;
  duplicate_original: boolean;
  warnings: string[];
  pages?: { number: number; label: string; flagged: boolean }[];
};
type Draft = {
  revision: number;
  fragments: string[];
  tables: string[][][];
  supplement: string;
  note: string;
};
type PageResult = {
  page: {
    number: number;
    label: string;
    kind: string;
    warnings: string[];
    duplicate_of?: number;
    fragments: { text: string; bbox: Box | null; confidence: number | null }[];
    tables: { rows: string[][]; bbox: Box | null }[];
  };
  review: (Draft & { reviewed_at: string; editor_id: number }) | null;
  can_review: boolean;
};

const props = defineProps<{ resourceId: number }>();
const endpoint = `/resources/${props.resourceId}/extraction`;
const status = ref<Summary>();
const record = ref<PageResult>();
const draft = ref<Draft>();
const savedDraft = ref("");
const expected = ref<number>();
const loadedOnce = ref(false);
const loading = ref(false);
const loadError = ref(false);
const pageLoading = ref(false);
const pageError = ref(false);
const working = ref(false);
const pageNumber = ref(1);
const selectedPage = ref(1);
const tableIndex = ref(0);
const rowIndex = ref(0);
const previewOpen = ref(false);
const previewLoading = ref(false);
const previewUrl = ref("");
const previewType = ref("");
const historyRevision = ref<number>();
const history = ref<NonNullable<PageResult["review"]>>();
const historyLoading = ref(false);
let poll: ReturnType<typeof setTimeout> | undefined;
let disposed = false;

const stateLabels = {
  idle: "待识别",
  queued: "排队中",
  running: "识别中",
  ready: "待人工核对",
  failed: "识别失败",
};
const warningLabels: Record<string, string> = {
  no_text: "未识别到文字，可能为空白页或识别遗漏",
  low_confidence: "部分文字置信度偏低",
  blurry: "图像可能模糊",
  duplicate_page: "疑似重复页",
  missing_pages: "疑似缺页",
  page_count_mismatch: "页数与预期不符",
  truncated: "识别结果超出单页输出上限，请对照原件核查",
};
const errorLabels: Record<string, string> = {
  access_changed: "档案状态或授权已变化，请由当前有权限的人员重试。",
  storage: "原件暂无法读取，请稍后重试。",
  worker_interrupted: "识别进程多次中断，可重新发起。",
  timeout: "识别超时，可拆分文件后重新采集。",
  unsupported: "该文件格式暂不支持识别。",
  page_limit: "文档超过 200 页或没有可读取的页面。",
  size_limit: "文档内容超出解析上限。",
  no_content: "未提取到可供校对的内容。",
  parse_failed: "文件无法解析或本地识别引擎暂不可用。",
};
const activeTable = computed(() => draft.value?.tables[tableIndex.value]);
const activeRow = computed(() => activeTable.value?.[rowIndex.value]);
const currentTableBox = computed(() => record.value?.page.tables[tableIndex.value]?.bbox);

function pageOption(number: number) {
  const page = status.value?.pages?.[number - 1];
  return page ? page.label + (page.flagged ? " · 需核对" : "") : "位置 " + number;
}

function boxLabel(box: Box) {
  return (
    "左上 " +
    box
      .slice(0, 2)
      .map((item) => Math.round(item * 100) + "%")
      .join(", ") +
    " · 右下 " +
    box
      .slice(2)
      .map((item) => Math.round(item * 100) + "%")
      .join(", ")
  );
}

async function refresh() {
  if (disposed || loading.value) return;
  clearTimeout(poll);
  loading.value = true;
  loadError.value = false;
  try {
    const result = await api<Summary>(endpoint);
    if (disposed) return;
    status.value = result;
    if (!loadedOnce.value) expected.value = result.expected_pages ?? result.suggested_pages;
    loadedOnce.value = true;
    if (result.status === "queued" || result.status === "running") poll = setTimeout(refresh, 3000);
    if (result.status === "ready" && !record.value && !pageLoading.value)
      await selectPage(pageNumber.value);
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
}

async function submit() {
  if (working.value || !status.value?.can_start) return;
  working.value = true;
  try {
    await api(endpoint, {
      method: "post",
      data: {
        expected_pages: expected.value || null,
        retry_attempt: status.value.status === "failed" ? status.value.attempt : null,
      },
    });
    await refresh();
  } catch {
    // The request client displays the server message.
  } finally {
    working.value = false;
  }
}

function setDraft(value: PageResult) {
  const current = value.review;
  draft.value = {
    revision: current?.revision ?? 0,
    fragments: [...(current?.fragments ?? value.page.fragments.map((item) => item.text))],
    tables: (current?.tables ?? value.page.tables.map((table) => table.rows)).map((table) =>
      table.map((row) => [...row])
    ),
    supplement: current?.supplement || "",
    note: current?.note || "",
  };
  savedDraft.value = JSON.stringify(draft.value);
}

async function selectPage(number: number) {
  if (pageLoading.value) return;
  if (!(await discardChanges())) {
    selectedPage.value = pageNumber.value;
    return;
  }
  pageLoading.value = true;
  pageError.value = false;
  try {
    const result = await api<PageResult>(`${endpoint}/pages/${number}`);
    if (disposed) return;
    record.value = result;
    setDraft(result);
    pageNumber.value = selectedPage.value = number;
    tableIndex.value = rowIndex.value = 0;
    history.value = undefined;
    historyRevision.value = result.review?.revision;
  } catch {
    selectedPage.value = pageNumber.value;
    pageError.value = true;
  } finally {
    pageLoading.value = false;
  }
}

async function loadHistory() {
  if (!historyRevision.value || historyLoading.value) return;
  const number = pageNumber.value;
  historyLoading.value = true;
  try {
    const result = await api<PageResult>(`${endpoint}/pages/${number}`, {
      params: { revision: historyRevision.value },
    });
    if (!disposed && number === pageNumber.value) history.value = result.review ?? undefined;
  } catch {
    // The request client displays the server message.
  } finally {
    historyLoading.value = false;
  }
}

async function discardChanges() {
  if (!draft.value || JSON.stringify(draft.value) === savedDraft.value) return true;
  return Boolean(
    await ElMessageBox.confirm(
      "当前校对有未保存的改动，继续会舍弃这些改动。",
      "未保存的校对"
    ).catch(() => false)
  );
}

async function canClose() {
  return !working.value && (await discardChanges());
}

function addTable() {
  if (!draft.value) return;
  draft.value.tables.push([[""]]);
  tableIndex.value = draft.value.tables.length - 1;
  rowIndex.value = 0;
}

function addRow() {
  if (!activeTable.value || !activeRow.value) return;
  activeTable.value.push(Array.from({ length: activeRow.value.length }, () => ""));
  rowIndex.value = activeTable.value.length - 1;
}

function addColumn() {
  activeTable.value?.forEach((row) => row.push(""));
}

function removeRow() {
  if (!activeTable.value || activeTable.value.length <= 1) return;
  activeTable.value.splice(rowIndex.value, 1);
  rowIndex.value = Math.min(rowIndex.value, activeTable.value.length - 1);
}

async function save() {
  if (working.value || !draft.value || !record.value?.can_review) return;
  working.value = true;
  try {
    const response = await api<NonNullable<PageResult["review"]>>(
      `${endpoint}/pages/${pageNumber.value}`,
      {
        method: "put",
        data: draft.value,
      }
    );
    record.value.review = response;
    historyRevision.value = response.revision;
    setDraft(record.value);
    ElMessage.success("校对已保存");
    await refresh();
  } catch {
    // Keep the current draft when another reviewer saves first or the request fails.
  } finally {
    working.value = false;
  }
}

function clearPreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
}

async function openPreview() {
  if (previewLoading.value) return;
  previewLoading.value = true;
  try {
    const response = await request<Blob>({
      url: `/hospital/resources/${props.resourceId}/preview`,
      responseType: "blob",
      timeout: 120_000,
    });
    if (disposed) return;
    clearPreview();
    previewType.value = response.data.type;
    previewUrl.value = URL.createObjectURL(response.data);
    previewOpen.value = true;
  } catch {
    // Preview follows the existing controlled-copy policy.
  } finally {
    previewLoading.value = false;
  }
}

onMounted(refresh);
defineExpose({ canClose });
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(poll);
  clearPreview();
});
</script>

<style scoped>
.proofread,
.pages,
.page,
.fragment {
  display: grid;
  gap: 0.75rem;
}
.actions,
.expected {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.expected :deep(.el-select),
.actions > :deep(.el-select) {
  width: 10rem;
}
.expected :deep(.el-input-number) {
  width: 6rem;
}
.page h3,
.page h4,
.proofread p {
  margin: 0;
}
.quality,
.warnings {
  color: var(--el-color-warning-dark-2);
}
.coordinates,
.machine {
  color: var(--el-text-color-secondary);
  overflow-wrap: anywhere;
}
.machine,
.original-tables pre {
  white-space: pre-wrap;
}
.table-wrap {
  max-height: 18rem;
  overflow: auto;
}
.table-wrap table {
  border-collapse: collapse;
  min-width: 100%;
}
.table-wrap :is(th, td) {
  border: 1px solid var(--el-border-color);
  padding: 0.35rem 0.6rem;
  text-align: left;
}
.table-wrap td {
  min-width: 5rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.table-wrap .current {
  background: var(--el-color-primary-light-9);
}
.cells {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
  gap: 0.5rem;
}
.preview-image {
  display: block;
  margin: auto;
  max-width: 100%;
  max-height: 72vh;
}
.preview-pdf {
  width: 100%;
  height: 70vh;
  border: 0;
}
</style>
