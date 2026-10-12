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

        <ElAlert
          v-if="documentTask"
          class="task-alert"
          :type="documentTaskAlertType"
          :closable="taskFinished"
          show-icon
          @close="documentTask = undefined"
        >
          <template #title>
            <div class="task-title">
              <span>{{ documentTask.message || "文档处理任务已提交" }}</span>
              <ElTag size="small" :type="documentTaskTagType">{{ documentTaskStatusText }}</ElTag>
            </div>
          </template>
          <ElProgress
            :percentage="Math.round(documentTask.progress || 0)"
            :status="documentTaskProgressStatus"
          />
          <div v-if="documentTask.error" class="task-error">{{ documentTask.error }}</div>
        </ElAlert>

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

        <FileUploadDialog
          v-model="uploadDialogVisible"
          :kb-id="kbId"
          @success="handleUploadSuccess"
        />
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
import { computed, h, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElTag } from "element-plus";
import { Search, Upload } from "@element-plus/icons-vue";
import { useTable } from "@/hooks/core/useTable";
import type { ColumnOption } from "@/types/component";
import KnowledgeBaseAPI, {
  type KnowledgeBaseDatabaseInfo,
  type KnowledgeDocument,
  type KnowledgeDocumentQuery,
  type KnowledgeDocumentTask,
  type AddKnowledgeDocumentsResult,
} from "@/api/module_knowledge/knowledge_base";
import FileUploadDialog from "./components/FileUploadDialog.vue";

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
const documentTask = ref<KnowledgeDocumentTask>();
let trackedTaskId = "";

const taskFinished = computed(() =>
  ["success", "failed", "cancelled"].includes(documentTask.value?.status || "")
);
const documentTaskStatusText = computed(() => {
  const labels: Record<string, string> = {
    pending: "排队中",
    running: "处理中",
    success: "已完成",
    failed: "失败",
    cancelled: "已取消",
  };
  return labels[documentTask.value?.status || ""] || documentTask.value?.status || "未知";
});
const documentTaskAlertType = computed(() => {
  if (documentTask.value?.status === "success") return "success" as const;
  if (["failed", "cancelled"].includes(documentTask.value?.status || "")) return "error" as const;
  return "info" as const;
});
const documentTaskTagType = computed(() => {
  if (documentTask.value?.status === "success") return "success" as const;
  if (["failed", "cancelled"].includes(documentTask.value?.status || "")) return "danger" as const;
  return "warning" as const;
});
const documentTaskProgressStatus = computed(() => {
  if (documentTask.value?.status === "success") return "success" as const;
  if (["failed", "cancelled"].includes(documentTask.value?.status || ""))
    return "exception" as const;
  return undefined;
});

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
  // 文档接口的分页数据位于标准响应的 data 中，这里显式映射，避免表格拿到外层响应后为空。
  transform: {
    responseAdapter: (response) => {
      // useTable 的泛型会解包 AxiosResponse，但运行时传入的仍是原始 Axios 响应。
      const pageResult = (
        response as unknown as {
          data: {
            data: {
              items: KnowledgeDocument[];
              total: number;
              page_no: number;
              page_size: number;
              has_next: boolean;
            };
          };
        }
      ).data.data;
      return {
        records: pageResult.items || [],
        total: pageResult.total || 0,
        current: pageResult.page_no || 1,
        size: pageResult.page_size || 10,
        has_next: pageResult.has_next,
      };
    },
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

function openUploadDialog() {
  uploadDialogVisible.value = true;
}

function delay(milliseconds: number) {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}

async function trackDocumentTask(taskId: string) {
  trackedTaskId = taskId;
  let unchangedPendingCount = 0;
  while (trackedTaskId === taskId) {
    try {
      const response = await KnowledgeBaseAPI.getDocumentTask(kbId.value, taskId);
      const previousStatus = documentTask.value?.status;
      documentTask.value = response.data.data;
      if (documentTask.value.status === "pending") unchangedPendingCount += 1;
      else unchangedPendingCount = 0;

      if (documentTask.value.status !== previousStatus || documentTask.value.status === "running") {
        await Promise.all([refreshData(), loadDatabaseInfo()]);
      }
      if (taskFinished.value) {
        trackedTaskId = "";
        await Promise.all([refreshData(), loadDatabaseInfo()]);
        return;
      }
      // pending 长时间无 worker 消费时降低轮询频率，避免持续高频请求。
      await delay(unchangedPendingCount > 15 ? 5000 : 2000);
    } catch {
      return;
    }
  }
}

function handleUploadSuccess(task: AddKnowledgeDocumentsResult) {
  refreshData();
  loadDatabaseInfo();
  if (task.task_id) {
    documentTask.value = {
      id: String(task.task_id),
      name: "知识库文档处理",
      type: "knowledge_ingest",
      status: task.status === "success" ? "success" : "pending",
      progress: task.status === "success" ? 100 : 0,
      message: task.message,
    };
    void trackDocumentTask(String(task.task_id));
  }
}

onMounted(() => {
  loadDatabaseInfo();
});

onBeforeUnmount(() => {
  trackedTaskId = "";
});
</script>

<style scoped lang="scss">
.knowledge-base-config {
  > :deep(.el-tabs) {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
  }

  :deep(.el-tabs__content) {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
  }

  :deep(.el-tab-pane) {
    flex: 1;
    min-height: 0;
  }

  :deep(.el-tab-pane[aria-hidden="false"]) {
    display: flex;
    flex-direction: column;
  }
}

.kb-info-card {
  margin-bottom: 12px;
}

.task-alert {
  margin-bottom: 12px;
}

.task-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.task-error {
  margin-top: 8px;
  color: var(--el-color-danger);
  font-size: 13px;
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
