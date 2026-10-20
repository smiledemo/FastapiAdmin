<template>
  <div class="graph-section">
    <div class="graph-toolbar">
      <div class="toolbar-left">
        <ElInput
          v-model="searchText"
          clearable
          placeholder="搜索实体"
          style="width: 240px"
          @keyup.enter="loadGraph"
          @clear="loadGraph"
        >
          <template #append><ElButton :icon="Search" @click="loadGraph" /></template>
        </ElInput>
        <ElButton :icon="Refresh" :loading="graphLoading" @click="refreshAll">刷新</ElButton>
      </div>
      <div class="toolbar-right">
        <ElPopover placement="bottom-end" :width="320" trigger="click">
          <template #reference>
            <ElButton :icon="Setting">显示设置</ElButton>
          </template>
          <ElForm label-position="top">
            <ElFormItem label="最大节点数">
              <ElInputNumber v-model="queryParams.max_nodes" :min="10" :max="1000" :step="10" />
            </ElFormItem>
            <ElFormItem label="搜索深度">
              <ElInputNumber v-model="queryParams.max_depth" :min="1" :max="5" />
            </ElFormItem>
            <ElFormItem label="排除 Chunk 节点">
              <ElSwitch v-model="queryParams.exclude_chunk" />
            </ElFormItem>
            <ElButton type="primary" style="width: 100%" @click="loadGraph">应用</ElButton>
          </ElForm>
        </ElPopover>
        <ElButton :icon="DataAnalysis" @click="buildDrawerVisible = true">
          索引管理<span v-if="pendingChunks">（{{ pendingChunks }}）</span>
        </ElButton>
      </div>
    </div>

    <div class="graph-canvas" v-loading="graphLoading">
      <div ref="chartRef" class="chart"></div>
      <ElEmpty
        v-if="graphLoaded && !graphLoading && !graphData.nodes.length"
        class="graph-empty"
        :description="searchText ? '未找到匹配实体' : '暂无知识图谱数据'"
      >
        <ElButton v-if="searchText" type="primary" @click="clearSearch">清空搜索</ElButton>
        <ElButton v-else-if="!buildStatus?.locked" type="primary" @click="openGraphConfig">
          配置抽取器
        </ElButton>
        <ElButton v-else-if="pendingChunks && !isBuildActive" type="primary" @click="startBuild">
          开始索引
        </ElButton>
      </ElEmpty>
      <div v-if="graphData.nodes.length" class="graph-statistics">
        <span>节点 {{ graphData.nodes.length }}</span>
        <span>关系 {{ graphData.edges.length }}</span>
      </div>
    </div>

    <ElDrawer v-model="buildDrawerVisible" title="知识图谱索引管理" size="420px">
      <div v-loading="statusLoading" class="build-panel">
        <div class="status-line">
          <span>当前状态</span>
          <ElTag :type="buildStatusTag.type">{{ buildStatusTag.text }}</ElTag>
        </div>
        <ElProgress
          v-if="isBuildActive"
          :percentage="buildStatus?.build_task_progress || 0"
          :stroke-width="10"
        />
        <div class="stats-grid">
          <div v-for="item in buildStats" :key="item.label" class="stat-card">
            <strong>{{ item.value }}</strong
            ><span>{{ item.label }}</span>
          </div>
        </div>
        <ElAlert
          v-if="!buildStatus?.locked"
          type="info"
          :closable="false"
          description="请先配置抽取模型和实体关系 Schema，再开始图谱索引。"
        />
        <div class="build-actions">
          <ElButton v-if="!buildStatus?.locked" type="primary" @click="openGraphConfig">
            配置抽取器
          </ElButton>
          <ElButton
            v-else
            type="primary"
            :loading="actionLoading"
            :disabled="isBuildActive || !pendingChunks"
            @click="startBuild"
          >
            {{ isBuildActive ? "构建中" : "开始索引" }}
          </ElButton>
          <ElButton v-if="buildStatus?.locked && !isBuildActive" @click="openGraphConfig">
            修改配置
          </ElButton>
          <ElButton
            v-if="vectorFailedCount && !isBuildActive"
            :loading="actionLoading"
            @click="retryVectors"
          >
            重试失败向量
          </ElButton>
          <ElButton v-if="extractionFailedCount" type="warning" plain @click="openFailedChunks">
            查看抽取失败
          </ElButton>
          <ElButton
            v-if="buildStatus?.locked && !isBuildActive"
            type="danger"
            plain
            :loading="actionLoading"
            @click="confirmReset"
          >
            重置图谱
          </ElButton>
        </div>
      </div>
    </ElDrawer>

    <ElDialog
      v-model="configDialogVisible"
      :title="buildStatus?.locked ? '修改图谱抽取配置' : '配置图谱抽取器'"
      width="640px"
    >
      <ElAlert
        v-if="buildStatus?.locked"
        class="config-warning"
        type="warning"
        show-icon
        :closable="false"
        title="修改配置仅影响后续构建；已构建图谱不会自动重算。"
      />
      <ElForm label-position="top">
        <ElFormItem label="抽取器类型"><ElTag type="primary">LLM</ElTag></ElFormItem>
        <ElFormItem label="抽取模型" required>
          <ElSelect
            v-model="configForm.model_spec"
            filterable
            placeholder="选择抽取模型"
            style="width: 100%"
          >
            <ElOption
              v-for="model in chatModels"
              :key="model.value"
              :label="model.label"
              :value="model.value"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="Schema">
          <ElInput
            v-model="configForm.schema"
            type="textarea"
            :rows="6"
            placeholder="描述实体类型、关系类型和属性约束"
          />
        </ElFormItem>
        <div class="form-grid">
          <ElFormItem label="LLM 抽取并发数">
            <ElInputNumber v-model="configForm.concurrency_count" :min="1" :max="1000" />
          </ElFormItem>
          <ElFormItem label="单次抽取超时（秒）">
            <ElInputNumber v-model="configForm.timeout_seconds" :min="1" :max="600" :step="10" />
          </ElFormItem>
        </div>
        <ElFormItem label="模型参数 JSON">
          <ElInput v-model="configForm.model_params_text" placeholder='例如 {"temperature": 0.1}' />
        </ElFormItem>
      </ElForm>
      <template #footer>
        <ElButton @click="configDialogVisible = false">取消</ElButton>
        <ElButton type="primary" :loading="configSaving" @click="saveGraphConfig">保存</ElButton>
      </template>
    </ElDialog>

    <ElDialog v-model="failedDialogVisible" title="抽取失败 Chunk" width="760px">
      <div v-loading="failedLoading">
        <ElEmpty v-if="!failedLoading && !failedChunks.length" description="暂无失败 Chunk" />
        <ElTabs v-else>
          <ElTabPane
            v-for="(chunk, index) in failedChunks"
            :key="chunk.chunk_id"
            :label="`样例 ${index + 1}`"
          >
            <div class="failed-meta">
              <span>Chunk {{ Number(chunk.chunk_index || 0) + 1 }}</span>
              <span>{{ chunk.file_id }}</span>
              <span>尝试 {{ chunk.details?.attempt_count ?? "-" }} 次</span>
            </div>
            <ElAlert
              type="error"
              :closable="false"
              :title="chunk.details?.last_error || '未记录失败原因'"
            />
            <pre class="failed-content">{{ chunk.content }}</pre>
          </ElTabPane>
        </ElTabs>
      </div>
    </ElDialog>

    <ElDrawer
      v-model="detailVisible"
      :title="selectedItemType === 'node' ? '实体详情' : '关系详情'"
      size="380px"
    >
      <ElDescriptions v-if="selectedItem" :column="1" border>
        <ElDescriptionsItem v-for="(value, key) in selectedDetails" :key="key" :label="String(key)">
          {{ formatDetailValue(value) }}
        </ElDescriptionsItem>
      </ElDescriptions>
    </ElDrawer>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import * as echarts from "echarts";
import { ElMessage, ElMessageBox } from "element-plus";
import { DataAnalysis, Refresh, Search, Setting } from "@element-plus/icons-vue";
import ModelProviderAPI from "@/api/module_model_provider/model_provider";
import KnowledgeBaseAPI, {
  type GraphBuildStatus,
  type GraphFailedChunk,
  type KnowledgeGraphData,
  type KnowledgeGraphEdge,
  type KnowledgeGraphNode,
} from "@/api/module_knowledge/knowledge_base";

const props = defineProps<{ kbId: string; active: boolean }>();
const chartRef = ref<HTMLDivElement>();
const graphData = ref<KnowledgeGraphData>({ nodes: [], edges: [] });
const graphLoading = ref(false);
const graphLoaded = ref(false);
const statusLoading = ref(false);
const actionLoading = ref(false);
const configSaving = ref(false);
const failedLoading = ref(false);
const buildDrawerVisible = ref(false);
const configDialogVisible = ref(false);
const failedDialogVisible = ref(false);
const detailVisible = ref(false);
const searchText = ref("");
const buildStatus = ref<GraphBuildStatus>();
const failedChunks = ref<GraphFailedChunk[]>([]);
const selectedItem = ref<KnowledgeGraphNode | KnowledgeGraphEdge>();
const selectedItemType = ref<"node" | "edge">("node");
const chatModels = ref<Array<{ label: string; value: string }>>([]);
const queryParams = reactive({ max_nodes: 100, max_depth: 2, exclude_chunk: true });
const configForm = reactive({
  model_spec: "",
  schema: "",
  concurrency_count: 50,
  timeout_seconds: 60,
  model_params_text: "",
});
let chart: echarts.ECharts | undefined;
let resizeObserver: ResizeObserver | undefined;
let pollTimer: number | undefined;

const pendingChunks = computed(() => Number(buildStatus.value?.pending_chunks || 0));
const extractionFailedCount = computed(() =>
  Number(buildStatus.value?.extraction_counts?.failed || 0)
);
const vectorFailedCount = computed(() => Number(buildStatus.value?.vector_counts?.failed || 0));
const isBuildActive = computed(() =>
  ["pending", "running"].includes(buildStatus.value?.build_task_status || "")
);
const buildStatusTag = computed(() => {
  if (isBuildActive.value) return { text: "构建中", type: "primary" as const };
  if (buildStatus.value?.build_task_status === "failed")
    return { text: "执行异常", type: "danger" as const };
  if (buildStatus.value?.build_task_status === "completed")
    return { text: "执行完成", type: "success" as const };
  if (buildStatus.value?.locked) return { text: "已配置", type: "success" as const };
  return { text: "未配置", type: "warning" as const };
});
const buildStats = computed(() => [
  { label: "总 Chunk", value: buildStatus.value?.total_chunks ?? "-" },
  { label: "待构建", value: buildStatus.value?.pending_chunks ?? "-" },
  { label: "已构建", value: buildStatus.value?.indexed_chunks ?? "-" },
  { label: "结构完成", value: buildStatus.value?.structured_chunks ?? "-" },
  { label: "抽取失败", value: extractionFailedCount.value },
  { label: "向量失败", value: vectorFailedCount.value },
  { label: "实体", value: buildStatus.value?.entity_count ?? "-" },
  { label: "关系", value: buildStatus.value?.relationship_count ?? "-" },
]);
const selectedDetails = computed(() => {
  if (!selectedItem.value) return {};
  return selectedItemType.value === "node"
    ? {
        名称: (selectedItem.value as KnowledgeGraphNode).name,
        类型: (selectedItem.value as KnowledgeGraphNode).type,
        ...(selectedItem.value.properties || {}),
      }
    : {
        关系: (selectedItem.value as KnowledgeGraphEdge).type,
        起点: (selectedItem.value as KnowledgeGraphEdge).source_id,
        终点: (selectedItem.value as KnowledgeGraphEdge).target_id,
        ...(selectedItem.value.properties || {}),
      };
});

function errorMessage(error: unknown, fallback: string) {
  const e = error as { response?: { data?: { detail?: string; msg?: string } }; message?: string };
  return e.response?.data?.detail || e.response?.data?.msg || e.message || fallback;
}

function nodeColor(type?: string) {
  const palette = ["#409eff", "#67c23a", "#e6a23c", "#f56c6c", "#9b72cf", "#19b5a5"];
  const text = type || "Entity";
  let hash = 0;
  for (const char of text) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return type === "Chunk" ? "#909399" : palette[hash % palette.length];
}

function renderGraph() {
  if (!chartRef.value) return;
  chart ||= echarts.init(chartRef.value);
  const ids = new Set(graphData.value.nodes.map((node) => String(node.id)));
  chart.setOption(
    {
      tooltip: {
        formatter: (params: { dataType: string; data: { name?: string; value?: string } }) =>
          params.dataType === "node" ? params.data.name || "" : params.data.value || "",
      },
      animationDurationUpdate: 400,
      series: [
        {
          type: "graph",
          layout: "force",
          roam: true,
          draggable: true,
          force: { repulsion: 260, edgeLength: [70, 160], gravity: 0.08 },
          label: { show: true, position: "right", formatter: "{b}" },
          edgeSymbol: ["none", "arrow"],
          edgeSymbolSize: 7,
          lineStyle: { color: "source", opacity: 0.55, curveness: 0.08 },
          emphasis: { focus: "adjacency", lineStyle: { width: 3 } },
          data: graphData.value.nodes.map((node) => ({
            id: String(node.id),
            name: node.name,
            symbolSize: node.type === "Chunk" ? 24 : 38,
            itemStyle: { color: nodeColor(node.type) },
            original: node,
          })),
          links: graphData.value.edges
            .filter((edge) => ids.has(String(edge.source_id)) && ids.has(String(edge.target_id)))
            .map((edge) => ({
              source: String(edge.source_id),
              target: String(edge.target_id),
              value: edge.type || "RELATED_TO",
              original: edge,
              label: { show: true, formatter: edge.type || "" },
            })),
        },
      ],
    },
    true
  );
  chart.off("click");
  chart.on("click", (params) => {
    const data = params.data as { original?: KnowledgeGraphNode | KnowledgeGraphEdge };
    if (!data?.original) return;
    selectedItem.value = data.original;
    selectedItemType.value = params.dataType === "edge" ? "edge" : "node";
    detailVisible.value = true;
  });
}

async function loadGraph() {
  if (!props.kbId || !props.active) return;
  graphLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getGraphSubgraph(props.kbId, {
      node_label: searchText.value.trim() || "*",
      ...queryParams,
    });
    graphData.value = response.data.data || { nodes: [], edges: [] };
    await nextTick();
    renderGraph();
  } catch (error) {
    ElMessage.error(errorMessage(error, "加载知识图谱失败"));
  } finally {
    graphLoading.value = false;
    graphLoaded.value = true;
  }
}

async function loadBuildStatus() {
  if (!props.kbId || !props.active) return;
  statusLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getGraphBuildStatus(props.kbId);
    buildStatus.value = response.data.data;
  } catch (error) {
    ElMessage.error(errorMessage(error, "加载图谱构建状态失败"));
  } finally {
    statusLoading.value = false;
  }
}

async function refreshAll() {
  await Promise.all([loadGraph(), loadBuildStatus()]);
}

function clearSearch() {
  searchText.value = "";
  void loadGraph();
}

async function loadChatModels() {
  if (chatModels.value.length) return;
  try {
    const response = await ModelProviderAPI.getModelsGroupByProvider("chat");
    chatModels.value = (response.data.data || []).flatMap((group) =>
      group.models.map((model) => ({
        label: `${group.provider_id} / ${model.display_name || model.model_id}`,
        value: `${group.provider_id}:${model.model_id}`,
      }))
    );
  } catch (error) {
    ElMessage.error(errorMessage(error, "加载模型列表失败"));
  }
}

function openGraphConfig() {
  const options = buildStatus.value?.config?.extractor_options || {};
  configForm.model_spec = String(options.model_spec || "");
  configForm.schema = String(options.schema || "");
  configForm.concurrency_count = Number(options.concurrency_count || 50);
  configForm.timeout_seconds = Number(options.timeout_seconds || 60);
  configForm.model_params_text = options.model_params ? JSON.stringify(options.model_params) : "";
  configDialogVisible.value = true;
  void loadChatModels();
}

async function saveGraphConfig() {
  if (!configForm.model_spec) return ElMessage.warning("请选择抽取模型");
  let modelParams: Record<string, unknown> = {};
  try {
    if (configForm.model_params_text.trim()) {
      const parsed = JSON.parse(configForm.model_params_text);
      if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error();
      modelParams = parsed;
    }
  } catch {
    return ElMessage.warning("模型参数必须是合法 JSON 对象");
  }
  configSaving.value = true;
  try {
    await KnowledgeBaseAPI.configureGraphBuild(props.kbId, {
      extractor_type: "llm",
      extractor_options: {
        model_spec: configForm.model_spec,
        schema: configForm.schema.trim(),
        concurrency_count: configForm.concurrency_count,
        timeout_seconds: configForm.timeout_seconds,
        model_params: modelParams,
      },
    });
    ElMessage.success("图谱抽取配置已保存");
    configDialogVisible.value = false;
    await loadBuildStatus();
  } catch (error) {
    ElMessage.error(errorMessage(error, "保存图谱抽取配置失败"));
  } finally {
    configSaving.value = false;
  }
}

async function startBuild() {
  actionLoading.value = true;
  try {
    await KnowledgeBaseAPI.startGraphBuild(props.kbId);
    ElMessage.success("图谱构建任务已提交");
    await loadBuildStatus();
  } catch (error) {
    ElMessage.error(errorMessage(error, "提交图谱构建任务失败"));
  } finally {
    actionLoading.value = false;
  }
}

async function retryVectors() {
  actionLoading.value = true;
  try {
    await KnowledgeBaseAPI.reconcileGraphBuild(props.kbId);
    ElMessage.success("图谱向量修复任务已提交");
    await loadBuildStatus();
  } catch (error) {
    ElMessage.error(errorMessage(error, "提交向量修复任务失败"));
  } finally {
    actionLoading.value = false;
  }
}

async function openFailedChunks() {
  failedDialogVisible.value = true;
  failedLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getGraphFailedChunks(props.kbId);
    failedChunks.value = response.data.data?.samples || [];
  } catch (error) {
    ElMessage.error(errorMessage(error, "加载失败 Chunk 失败"));
  } finally {
    failedLoading.value = false;
  }
}

async function confirmReset() {
  try {
    await ElMessageBox.confirm(
      "将删除该知识库在 Neo4j 中的图谱，并清空抽取结果和配置。是否继续？",
      "重置知识图谱",
      { type: "warning", confirmButtonText: "确认重置" }
    );
    actionLoading.value = true;
    await KnowledgeBaseAPI.resetGraphBuild(props.kbId);
    graphData.value = { nodes: [], edges: [] };
    renderGraph();
    ElMessage.success("知识图谱已重置");
    await loadBuildStatus();
  } catch (error) {
    if (error !== "cancel" && error !== "close")
      ElMessage.error(errorMessage(error, "重置知识图谱失败"));
  } finally {
    actionLoading.value = false;
  }
}

function formatDetailValue(value: unknown) {
  return typeof value === "object" ? JSON.stringify(value) : String(value ?? "-");
}

function updatePolling(active: boolean) {
  if (pollTimer) window.clearInterval(pollTimer);
  pollTimer = active ? window.setInterval(loadBuildStatus, 5000) : undefined;
}

watch(
  () => props.active,
  (active) => {
    if (active) {
      void refreshAll();
      nextTick(() => chart?.resize());
    }
  },
  { immediate: true }
);
watch(
  () => props.kbId,
  () => props.active && void refreshAll()
);
watch(isBuildActive, updatePolling, { immediate: true });

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer);
  resizeObserver?.disconnect();
  chart?.dispose();
});

watch(chartRef, (element) => {
  if (!element) return;
  resizeObserver = new ResizeObserver(() => chart?.resize());
  resizeObserver.observe(element);
});
</script>

<style scoped lang="scss">
.graph-section {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  padding-top: 16px;
}
.graph-toolbar {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.toolbar-left,
.toolbar-right,
.build-actions,
.status-line,
.failed-meta {
  display: flex;
  align-items: center;
  gap: 10px;
}
.graph-canvas {
  position: relative;
  flex: 1;
  min-height: 460px;
  overflow: hidden;
  border: 1px solid var(--el-border-color);
  border-radius: 10px;
  background: var(--el-bg-color);
}
.chart {
  width: 100%;
  height: 100%;
  min-height: 460px;
}
.graph-empty {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  justify-content: center;
  background: var(--el-bg-color);
}
.graph-statistics {
  position: absolute;
  right: 14px;
  bottom: 14px;
  display: flex;
  gap: 14px;
  padding: 8px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color-overlay);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  box-shadow: var(--el-box-shadow-light);
}
.build-panel {
  min-height: 300px;
}
.status-line {
  justify-content: space-between;
  margin-bottom: 18px;
}
.stats-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
  margin: 18px 0;
}
.stat-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 14px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}
.stat-card strong {
  font-size: 20px;
}
.stat-card span {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.build-actions {
  align-items: stretch;
  flex-direction: column;
  margin-top: 20px;
}
.build-actions .el-button {
  margin-left: 0;
}
.config-warning {
  margin-bottom: 16px;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.form-grid :deep(.el-input-number) {
  width: 100%;
}
.failed-meta {
  flex-wrap: wrap;
  margin-bottom: 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.failed-content {
  max-height: 320px;
  overflow: auto;
  padding: 12px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  white-space: pre-wrap;
  word-break: break-word;
}
@media (max-width: 760px) {
  .graph-toolbar {
    align-items: stretch;
    flex-direction: column;
  }
  .toolbar-left,
  .toolbar-right {
    flex-wrap: wrap;
  }
}
</style>
