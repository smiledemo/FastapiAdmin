<template>
  <div class="fa-full-height knowledge-base-config">
    <ElTabs v-model="activeTab">
      <ElTabPane label="文件管理" name="files">
        <ElCard class="kb-info-card" shadow="never">
          <div class="kb-summary">
            <div class="kb-primary-info">
              <span class="kb-name">{{ databaseInfo.name || "未命名知识库" }}</span>
              <span class="kb-meta">嵌入模型：{{ databaseInfo.embedding_model_spec || "-" }}</span>
            </div>
            <div class="kb-stats">
              <span v-for="item in statItems" :key="item.label" class="kb-stat">
                <strong>{{ item.value }}</strong>
                <span>{{ item.label }}</span>
              </span>
            </div>
            <ElButton :loading="infoLoading" text type="primary" @click="loadDatabaseInfo">
              刷新
            </ElButton>
          </div>
        </ElCard>

        <ElCard class="fa-table-card" shadow="hover">
          <template #header>
            <div class="flex items-center justify-between gap-3">
              <span class="font-medium">文件列表</span>
              <div class="flex items-center gap-2">
                <ElButton type="primary" :icon="Upload" @click="openUploadDialog"
                  >上传文件</ElButton
                >
                <ElInput
                  v-model="keyword"
                  clearable
                  placeholder="搜索文件名"
                  style="width: 240px"
                  @keyup.enter="handleSearch"
                  @clear="handleSearch"
                >
                  <template #append>
                    <ElButton :icon="Search" @click="handleSearch" />
                  </template>
                </ElInput>
                <ElButton :loading="loading" @click="refreshData">刷新</ElButton>
              </div>
            </div>
          </template>

          <FaTable
            :loading="loading"
            :data="data"
            :columns="columns"
            :pagination="pagination"
            @pagination:size-change="handleSizeChange"
            @pagination:current-change="handleCurrentChange"
          />
        </ElCard>

        <ElDialog
          v-model="uploadDialogVisible"
          title="添加文件"
          width="min(860px, calc(100vw - 32px))"
          destroy-on-close
          @closed="resetUploadDialog"
        >
          <div class="upload-dialog-tabs">
            <span class="upload-dialog-tab is-active"
              ><ElIcon><Upload /></ElIcon>上传文件</span
            >
            <span class="upload-dialog-tab is-disabled"
              ><ElIcon><FolderOpened /></ElIcon>上传文件夹</span
            >
            <span class="upload-dialog-tab is-disabled"
              ><ElIcon><Link /></ElIcon>解析 URL</span
            >
            <span class="upload-dialog-tab is-disabled"
              ><ElIcon><Folder /></ElIcon>工作区</span
            >
            <ElCheckbox v-model="autoIndex" class="auto-index-checkbox">上传后自动入库</ElCheckbox>
          </div>

          <section class="ocr-panel" v-loading="ocrLoading">
            <div class="ocr-panel-header">
              <div>
                <div class="ocr-label">OCR 引擎（仅应用于 PDF/图片文件）</div>
                <p class="ocr-hint">
                  <span
                    class="ocr-status-dot"
                    :class="{ 'is-ready': availableOcrEngines.length }"
                  />
                  已检测 {{ ocrEngines.length }} 个引擎，{{ availableOcrEngines.length }} 个可用
                </p>
              </div>
              <ElButton
                text
                type="primary"
                :icon="Refresh"
                :loading="ocrLoading"
                @click="loadOcrHealth"
                >重新检测</ElButton
              >
            </div>
            <ElSelect
              v-model="selectedOcrEngine"
              placeholder="暂无可用 OCR 引擎"
              class="w-full"
              popper-class="ocr-engine-select-popper"
              :disabled="ocrLoading || !availableOcrEngines.length"
            >
              <ElOption
                v-for="engine in sortedOcrEngines"
                :key="engine.value"
                :label="engine.label"
                :value="engine.value"
                :disabled="!engine.available"
              >
                <div class="ocr-engine-option" :class="{ 'is-unavailable': !engine.available }">
                  <div class="ocr-engine-option-main">
                    <span class="ocr-engine-name">{{ engine.label }}</span>
                    <ElTag
                      size="small"
                      effect="light"
                      :type="engine.available ? 'success' : 'danger'"
                    >
                      {{ engine.available ? "可用" : "不可用" }}
                    </ElTag>
                  </div>
                  <span v-if="engine.message" class="ocr-engine-message">{{ engine.message }}</span>
                </div>
              </ElOption>
            </ElSelect>
          </section>

          <ElUpload
            ref="uploadRef"
            v-model:file-list="uploadFileList"
            drag
            multiple
            :auto-upload="false"
            :accept="acceptedFileTypes"
            :before-upload="validateFile"
            class="knowledge-file-upload"
          >
            <ElIcon class="upload-icon"><UploadFilled /></ElIcon>
            <div class="el-upload__text">点击或将文件拖拽到此处</div>
            <template #tip>
              <div class="el-upload__tip">
                支持类型：{{ supportedFileTypesText || "加载中..." }}
              </div>
            </template>
          </ElUpload>

          <template #footer>
            <ElButton @click="uploadDialogVisible = false">取消</ElButton>
            <ElButton type="primary" :disabled="!uploadFileList.length">添加到知识库</ElButton>
          </template>
        </ElDialog>
      </ElTabPane>

      <ElTabPane label="检索测试" name="retrieval" />
      <ElTabPane label="知识图谱" name="graph" />
      <ElTabPane label="知识导图" name="mindmap" />
      <ElTabPane label="RAG 评估" name="rag-evaluation" />
      <ElTabPane label="评估基准" name="benchmark" />
    </ElTabs>
  </div>
</template>

<script setup lang="ts">
import { computed, h, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElTag } from "element-plus";
import type { UploadInstance, UploadRawFile, UploadUserFile } from "element-plus";
import {
  Folder,
  FolderOpened,
  Link,
  Refresh,
  Search,
  Upload,
  UploadFilled,
} from "@element-plus/icons-vue";
import { useTable } from "@/hooks/core/useTable";
import type { ColumnOption } from "@/types/component";
import KnowledgeBaseAPI, {
  type KnowledgeBaseDatabaseInfo,
  type KnowledgeDocument,
  type KnowledgeDocumentQuery,
  type OcrEngineOption,
  type OcrEngineHealth,
} from "@/api/module_knowledge/knowledge_base";

defineOptions({
  name: "KnowledgeBaseConfigure",
  inheritAttrs: false,
});

const route = useRoute();
const kbId = computed(() => String(route.params.kbId || ""));
const activeTab = ref("files");
const keyword = ref("");
const databaseInfo = ref<KnowledgeBaseDatabaseInfo>({ kb_id: "" });
const infoLoading = ref(false);
const uploadDialogVisible = ref(false);
const uploadRef = ref<UploadInstance>();
const uploadFileList = ref<UploadUserFile[]>([]);
const autoIndex = ref(false);
const ocrLoading = ref(false);
const selectedOcrEngine = ref("");
const ocrEngines = ref<
  Array<{ label: string; value: string; available: boolean; message: string }>
>([]);
const supportedFileTypes = ref<string[]>([]);

const acceptedFileTypes = computed(() => supportedFileTypes.value.join(","));
const supportedFileTypesText = computed(() => supportedFileTypes.value.join("、"));
const availableOcrEngines = computed(() => ocrEngines.value.filter((engine) => engine.available));
const sortedOcrEngines = computed(() =>
  [...ocrEngines.value].sort((a, b) => Number(b.available) - Number(a.available))
);

function formatNumber(value?: number) {
  return new Intl.NumberFormat("zh-CN").format(value || 0);
}

function formatFileSize(bytes?: number) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

const statItems = computed(() => {
  const stats = databaseInfo.value.stats || {};
  return [
    { label: "文件数", value: formatNumber(stats.file_count) },
    {
      label: "待入库数",
      value: formatNumber((stats.pending_parse_count || 0) + (stats.pending_index_count || 0)),
    },
    { label: "总大小", value: formatFileSize(stats.total_size) },
    { label: "Chunks", value: formatNumber(stats.chunk_count) },
    { label: "Tokens", value: formatNumber(stats.token_count) },
  ];
});

const statusMap: Record<string, { text: string; type: "info" | "warning" | "success" | "danger" }> =
  {
    uploaded: { text: "待解析", type: "info" },
    waiting: { text: "等待中", type: "warning" },
    processing: { text: "处理中", type: "warning" },
    parsing: { text: "解析中", type: "warning" },
    parsed: { text: "待入库", type: "info" },
    indexing: { text: "入库中", type: "warning" },
    indexed: { text: "已入库", type: "success" },
    error_indexing: { text: "入库失败", type: "danger" },
    error: { text: "处理失败", type: "danger" },
  };

const {
  columns,
  data,
  loading,
  pagination,
  replaceSearchParams,
  getData,
  handleSizeChange,
  handleCurrentChange,
  refreshData,
} = useTable({
  core: {
    apiFn: (params: KnowledgeDocumentQuery) => KnowledgeBaseAPI.getDocuments(kbId.value, params),
    apiParams: { page: 1, page_size: 10, status: "all" },
    paginationKey: { current: "page", size: "page_size" },
    columnsFactory: (): ColumnOption<KnowledgeDocument>[] => [
      { prop: "filename", label: "文件名", minWidth: 240, showOverflowTooltip: true },
      { prop: "file_type", label: "类型", width: 100, formatter: (row) => row.file_type || "-" },
      {
        prop: "file_size",
        label: "大小",
        width: 120,
        formatter: (row) => formatFileSize(row.file_size),
      },
      {
        prop: "chunk_count",
        label: "Chunks",
        width: 100,
        formatter: (row) => formatNumber(row.chunk_count),
      },
      {
        prop: "token_count",
        label: "Tokens",
        width: 120,
        formatter: (row) => formatNumber(row.token_count),
      },
      {
        prop: "status",
        label: "状态",
        width: 110,
        formatter: (row) => {
          const status = statusMap[row.status || ""] || {
            text: row.status || "-",
            type: "info" as const,
          };
          return h(ElTag, { type: status.type }, () => status.text);
        },
      },
      { prop: "created_time", label: "创建时间", minWidth: 170, showOverflowTooltip: true },
    ],
  },
});

async function loadDatabaseInfo() {
  if (!kbId.value) return;
  infoLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getDatabaseInfo(kbId.value);
    databaseInfo.value = response.data.data || { kb_id: kbId.value };
  } finally {
    infoLoading.value = false;
  }
}

function handleSearch() {
  replaceSearchParams({ keyword: keyword.value.trim() || undefined, page: 1 });
  getData();
}

function normalizeOcrEngine(engine: OcrEngineOption, health?: OcrEngineHealth) {
  const available = health?.status === "healthy";
  return {
    value: engine.engine_id,
    label: engine.label || engine.name || engine.engine_id,
    available,
    message:
      health?.message ||
      (available ? "连接正常，可用于文件解析" : "当前引擎不可用，请检查配置或服务状态"),
  };
}

async function loadUploadOptions() {
  ocrLoading.value = true;
  try {
    const [ocrResponse, fileTypesResponse] = await Promise.all([
      KnowledgeBaseAPI.getOcrEngineOptions(),
      KnowledgeBaseAPI.getSupportedFileTypes(),
    ]);
    const healthResponse = await KnowledgeBaseAPI.getOcrHealth().catch(() => undefined);
    // 接口均使用标准 ApiResponse 包装，健康状态以引擎 ID 为键返回。
    const ocrData = ocrResponse.data.data;
    const health = healthResponse?.data.data?.health || {};
    ocrEngines.value = (ocrData.engines || []).map((engine) =>
      normalizeOcrEngine(engine, health[engine.engine_id])
    );
    const defaultEngine = ocrEngines.value.find(
      (engine) => engine.value === ocrData.default_engine && engine.available
    );
    selectedOcrEngine.value = defaultEngine?.value || availableOcrEngines.value[0]?.value || "";
    supportedFileTypes.value = fileTypesResponse.data.data || [];
  } finally {
    ocrLoading.value = false;
  }
}

async function loadOcrHealth() {
  if (!ocrEngines.value.length) {
    await loadUploadOptions();
    return;
  }

  ocrLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getOcrHealth();
    const health = response.data.data?.health || {};
    ocrEngines.value = ocrEngines.value.map((engine) =>
      normalizeOcrEngine({ engine_id: engine.value, label: engine.label }, health[engine.value])
    );
    if (!availableOcrEngines.value.some((engine) => engine.value === selectedOcrEngine.value)) {
      selectedOcrEngine.value = availableOcrEngines.value[0]?.value || "";
    }
  } finally {
    ocrLoading.value = false;
  }
}

async function openUploadDialog() {
  uploadDialogVisible.value = true;
  if (!supportedFileTypes.value.length || !ocrEngines.value.length) {
    await loadUploadOptions();
  } else {
    await loadOcrHealth();
  }
}

function validateFile(file: UploadRawFile) {
  const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
  if (supportedFileTypes.value.length && !supportedFileTypes.value.includes(extension)) {
    ElMessage.warning(`暂不支持 ${extension} 类型的文件`);
    return false;
  }
  return true;
}

function resetUploadDialog() {
  uploadRef.value?.clearFiles();
  uploadFileList.value = [];
  autoIndex.value = false;
}

onMounted(() => {
  loadDatabaseInfo();
});
</script>

<style scoped lang="scss">
.knowledge-base-config {
  :deep(.el-tabs__content) {
    overflow: visible;
  }
}

.kb-info-card {
  margin-bottom: 12px;
}

.kb-summary {
  display: flex;
  align-items: center;
  min-height: 48px;
  gap: 28px;
}

.kb-primary-info {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 180px;
  gap: 6px;
}

.kb-name {
  color: var(--el-text-color-primary);
  font-size: 16px;
  font-weight: 600;
}

.kb-meta {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.kb-stats {
  display: flex;
  align-items: center;
  gap: 24px;
}

.kb-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  white-space: nowrap;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.kb-stat strong {
  color: var(--el-text-color-primary);
  font-size: 16px;
  font-weight: 600;
}

.upload-dialog-tabs {
  display: flex;
  align-items: center;
  gap: 28px;
  margin-bottom: 20px;
}

.upload-dialog-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--el-text-color-primary);
  font-size: 15px;
}

.upload-dialog-tab.is-active {
  color: var(--el-color-primary);
  font-weight: 600;
}

.upload-dialog-tab.is-disabled {
  color: var(--el-text-color-secondary);
}

.auto-index-checkbox {
  margin-left: auto;
  white-space: nowrap;
}

.ocr-panel {
  padding: 18px;
  margin-bottom: 20px;
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 10px;
  background: linear-gradient(
    135deg,
    var(--el-color-primary-light-9),
    var(--el-fill-color-lighter)
  );
}

.ocr-panel-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.ocr-label {
  color: var(--el-text-color-primary);
  font-size: 15px;
  font-weight: 600;
}

.ocr-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 0 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.ocr-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--el-color-danger);
  box-shadow: 0 0 0 3px var(--el-color-danger-light-8);
}

.ocr-status-dot.is-ready {
  background: var(--el-color-success);
  box-shadow: 0 0 0 3px var(--el-color-success-light-8);
}

:global(.ocr-engine-select-popper .el-select-dropdown__item) {
  height: auto;
  min-height: 48px;
  padding: 7px 14px;
  line-height: normal;
}

:global(.ocr-engine-select-popper .el-select-dropdown__item.is-disabled) {
  opacity: 1;
}

:global(.ocr-engine-option) {
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow: hidden;
}

:global(.ocr-engine-option-main) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

:global(.ocr-engine-name) {
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

:global(.ocr-engine-option.is-unavailable .ocr-engine-name),
:global(.ocr-engine-option.is-unavailable .ocr-engine-message) {
  color: var(--el-text-color-secondary);
}

:global(.ocr-engine-message) {
  overflow: hidden;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-file-upload {
  width: 100%;
}

.knowledge-file-upload :deep(.el-upload),
.knowledge-file-upload :deep(.el-upload-dragger) {
  width: 100%;
}

.knowledge-file-upload :deep(.el-upload-dragger) {
  padding: 34px 20px;
}

.upload-icon {
  margin-bottom: 10px;
  color: var(--el-color-primary);
  font-size: 32px;
}

@media (max-width: 680px) {
  .upload-dialog-tabs {
    flex-wrap: wrap;
    gap: 14px;
  }

  .auto-index-checkbox {
    width: 100%;
    margin-left: 0;
  }
}

@media (max-width: 960px) {
  .kb-summary {
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 16px;
  }

  .kb-stats {
    flex-wrap: wrap;
    gap: 16px;
  }
}
</style>
