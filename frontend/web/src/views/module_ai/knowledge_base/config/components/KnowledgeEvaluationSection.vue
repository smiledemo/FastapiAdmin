<template>
  <div class="evaluation-workspace">
    <ElAlert v-if="errorMessage" type="error" :title="errorMessage" show-icon class="mb-4">
      <template #default
        ><ElButton size="small" @click="() => loadOverview()">重试</ElButton></template
      >
    </ElAlert>

    <section class="evaluation-section">
      <header class="section-header">
        <div>
          <h3>
            评估基准 <ElTag round>{{ datasets.length }}</ElTag>
          </h3>
          <p>管理评估题目与标准答案，选择基准后可查看题目和关联测试。</p>
        </div>
        <ElDropdown
          split-button
          type="primary"
          @click="uploadVisible = true"
          @command="handleCreateCommand"
        >
          上传 JSONL
          <template #dropdown
            ><ElDropdownMenu
              ><ElDropdownItem command="generate">自动生成</ElDropdownItem></ElDropdownMenu
            ></template
          >
        </ElDropdown>
      </header>
      <ElCard shadow="never" class="list-card" v-loading="loading">
        <ElEmpty v-if="!loading && !datasets.length" description="暂无评估基准" />
        <div v-for="dataset in datasets" :key="dataset.dataset_id" class="list-row">
          <button
            class="row-main"
            :disabled="!isDatasetViewable(dataset)"
            @click="openDataset(dataset)"
          >
            <DocumentChecked class="row-icon" />
            <span class="row-copy"
              ><strong>{{ dataset.name }}</strong
              ><small>{{ dataset.description || "暂无描述" }}</small>
              <span v-if="isDatasetBuilding(dataset)" class="progress"
                ><ElProgress :percentage="datasetProgress(dataset)" :show-text="false" /><small>{{
                  datasetMessage(dataset)
                }}</small></span
              >
            </span>
            <span class="row-tags"
              ><ElTag v-if="dataset.has_gold_chunks" size="small">Gold Chunks</ElTag
              ><ElTag v-if="dataset.has_gold_answers" size="small">Gold Answer</ElTag
              ><ElTag
                v-if="statusOf(dataset) !== 'completed'"
                size="small"
                :type="statusType(statusOf(dataset))"
                >{{ statusText(statusOf(dataset)) }}</ElTag
              ></span
            >
            <span class="row-meta"
              >{{ dataset.item_count || 0 }} 题<br />{{ formatTime(dataset.created_at) }}</span
            >
          </button>
          <ElDropdown
            trigger="click"
            @command="(command: string) => datasetAction(command, dataset)"
          >
            <ElButton text :icon="MoreFilled" />
            <template #dropdown
              ><ElDropdownMenu>
                <ElDropdownItem v-if="statusOf(dataset) === 'failed'" command="resume"
                  >继续生成</ElDropdownItem
                >
                <ElDropdownItem command="download" :disabled="statusOf(dataset) !== 'completed'"
                  >下载</ElDropdownItem
                >
                <ElDropdownItem command="delete" divided :disabled="isDatasetBuilding(dataset)"
                  >删除</ElDropdownItem
                >
              </ElDropdownMenu></template
            >
          </ElDropdown>
        </div>
      </ElCard>
    </section>

    <section class="evaluation-section">
      <header class="section-header">
        <div>
          <h3>
            近期评估 <ElTag round>{{ runs.length }}</ElTag>
          </h3>
          <p>查看最近运行的 RAG 测试及逐题结果。</p>
        </div>
        <ElButton type="primary" :disabled="!completedDatasets.length" @click="runVisible = true"
          >新建评估</ElButton
        >
      </header>
      <ElCard shadow="never" class="list-card" v-loading="loading">
        <ElEmpty v-if="!loading && !runs.length" description="暂无评估记录" />
        <div v-for="run in runs.slice(0, 8)" :key="run.run_id" class="list-row">
          <button class="row-main" :disabled="!run.dataset_id" @click="openRun(run)">
            <DataAnalysis class="row-icon" />
            <span class="row-copy"
              ><strong>{{ run.name || run.run_id }}</strong
              ><small>{{ datasetName(run.dataset_id) }}</small>
              <span v-if="run.status === 'running'" class="progress"
                ><ElProgress :percentage="runProgress(run)" :show-text="false" /><small>{{
                  run.message || `${run.completed_items || 0}/${run.total_items || 0}`
                }}</small></span
              >
            </span>
            <ElTag size="small" :type="statusType(run.status)">{{ statusText(run.status) }}</ElTag>
            <span class="run-score"
              ><small>Recall@10</small><strong>{{ metric(run.metrics?.["recall@10"]) }}</strong
              ><small>综合评分</small><strong>{{ score(run.overall_score) }}</strong></span
            >
          </button>
          <ElButton text type="danger" :icon="Delete" @click="deleteRun(run)" />
        </div>
      </ElCard>
    </section>

    <ElDialog
      v-model="uploadVisible"
      title="上传评估基准"
      width="min(600px, calc(100vw - 32px))"
      destroy-on-close
    >
      <ElForm label-position="top"
        ><ElFormItem label="基准名称" required
          ><ElInput v-model="uploadForm.name" maxlength="100" /></ElFormItem
        ><ElFormItem label="描述"
          ><ElInput v-model="uploadForm.description" type="textarea" :rows="3" /></ElFormItem
        ><ElFormItem label="基准文件" required
          ><ElUpload
            drag
            :auto-upload="false"
            :limit="1"
            accept=".jsonl"
            :on-change="onUploadChange"
            :on-remove="() => (uploadFile = undefined)"
            ><UploadFilled class="upload-icon" />
            <div>点击或拖拽 JSONL 文件到此处（最大 100MB）</div></ElUpload
          ></ElFormItem
        ></ElForm
      >
      <template #footer
        ><ElButton @click="uploadVisible = false">取消</ElButton
        ><ElButton type="primary" :loading="submitting" @click="submitUpload"
          >上传</ElButton
        ></template
      >
    </ElDialog>

    <ElDialog
      v-model="generateVisible"
      title="自动生成评估基准"
      width="min(640px, calc(100vw - 32px))"
      @open="prepareGenerate"
    >
      <ElForm label-position="top"
        ><ElFormItem label="基准名称" required><ElInput v-model="generateForm.name" /></ElFormItem
        ><ElFormItem label="描述"
          ><ElInput v-model="generateForm.description" type="textarea" /></ElFormItem
        ><ElFormItem label="构建方式"
          ><ElRadioGroup v-model="generateForm.generation_mode"
            ><ElRadioButton value="vector">向量构建</ElRadioButton
            ><ElRadioButton value="graph_enhanced" :disabled="graphIndexedChunks <= 0"
              >图增强构建</ElRadioButton
            ></ElRadioGroup
          >
          <div class="form-tip">
            {{
              graphIndexedChunks > 0
                ? `已构建图谱的 chunks：${graphIndexedChunks}`
                : "知识库尚未完成图谱构建"
            }}
          </div></ElFormItem
        ><ElFormItem label="LLM 模型" required
          ><ElSelect
            v-model="generateForm.llm_model_spec"
            filterable
            placeholder="选择用于生成问题的模型"
            style="width: 100%"
            ><ElOption v-for="option in chatModels" :key="option.value" v-bind="option" /></ElSelect
        ></ElFormItem>
        <div class="form-grid">
          <ElFormItem label="问题数量"
            ><ElInputNumber v-model="generateForm.count" :min="1" :max="100" /></ElFormItem
          ><ElFormItem label="候选 Chunk 数"
            ><ElInputNumber v-model="generateForm.neighbors_count" :min="0" :max="10" /></ElFormItem
          ><ElFormItem label="构建并发数"
            ><ElInputNumber
              v-model="generateForm.concurrency_count"
              :min="1"
              :max="20" /></ElFormItem
          ><ElFormItem
            v-if="generateForm.generation_mode === 'graph_enhanced'"
            label="每轮扩展 Chunk 数"
            ><ElInputNumber v-model="generateForm.graph_expand_top_k" :min="1" :max="3"
          /></ElFormItem></div
      ></ElForm>
      <template #footer
        ><ElButton @click="generateVisible = false">取消</ElButton
        ><ElButton type="primary" :loading="submitting" @click="submitGenerate"
          >确定</ElButton
        ></template
      >
    </ElDialog>

    <ElDialog
      v-model="runVisible"
      title="新建评估"
      width="min(560px, calc(100vw - 32px))"
      @open="prepareRun"
    >
      <ElForm label-position="top"
        ><ElFormItem label="评估名称" required
          ><ElInput v-model="runForm.name" maxlength="100" /></ElFormItem
        ><ElFormItem label="评估基准" required
          ><ElSelect v-model="runForm.dataset_id" style="width: 100%"
            ><ElOption
              v-for="item in completedDatasets"
              :key="item.dataset_id"
              :label="`${item.name}（${item.item_count || 0} 题）`"
              :value="item.dataset_id" /></ElSelect
        ></ElFormItem>
        <div class="form-grid">
          <ElFormItem label="答案生成模型（可选）"
            ><ElSelect
              v-model="runForm.answer_llm"
              clearable
              filterable
              :disabled="!selectedRunDataset?.has_gold_answers"
              ><ElOption
                v-for="option in chatModels"
                :key="option.value"
                v-bind="option" /></ElSelect></ElFormItem
          ><ElFormItem label="答案评判模型（可选）"
            ><ElSelect
              v-model="runForm.judge_llm"
              clearable
              filterable
              :disabled="!selectedRunDataset?.has_gold_answers"
              ><ElOption
                v-for="option in chatModels"
                :key="option.value"
                v-bind="option" /></ElSelect
          ></ElFormItem>
        </div>
        <ElAlert type="info" :closable="false" :title="runHint"
      /></ElForm>
      <template #footer
        ><ElButton @click="runVisible = false">取消</ElButton
        ><ElButton type="primary" :loading="submitting" @click="submitRun"
          >开始评估</ElButton
        ></template
      >
    </ElDialog>

    <ElDrawer
      v-model="detailVisible"
      :title="detailDataset?.name || '评估详情'"
      size="min(1000px, 92vw)"
      @closed="stopDetailPolling"
    >
      <ElTabs v-model="detailTab"
        ><ElTabPane label="题目" name="questions"
          ><ElTable :data="detailDataset?.items || []" v-loading="detailLoading"
            ><ElTableColumn prop="item_index" label="#" width="64" /><ElTableColumn
              prop="query"
              label="问题"
              min-width="260" /><ElTableColumn
              v-if="detailDataset?.has_gold_chunks"
              label="Gold Chunks"
              min-width="220"
              ><template #default="{ row }">{{
                (row.gold_chunk_ids || []).join(", ") || "-"
              }}</template></ElTableColumn
            ><ElTableColumn
              v-if="detailDataset?.has_gold_answers"
              prop="gold_answer"
              label="Gold Answer"
              min-width="280" /></ElTable
          ><ElPagination
            class="pager"
            layout="total, prev, pager, next"
            :total="detailDataset?.pagination.total_items || 0"
            :page-size="50"
            @current-change="loadDatasetDetail"
        /></ElTabPane>
        <ElTabPane label="评估结果" name="results"
          ><div class="result-toolbar">
            <ElSelect v-model="selectedRunId" placeholder="选择评估" @change="() => loadResults(1)"
              ><ElOption
                v-for="item in datasetRuns"
                :key="item.run_id"
                :label="item.name || item.run_id"
                :value="item.run_id" /></ElSelect
            ><ElSelect v-model="resultFilter" @change="() => loadResults(1)"
              ><ElOption label="全部结果" value="all" /><ElOption
                label="仅查看错误"
                value="answer_errors" /><ElOption
                label="错误及 R@10 < 1"
                value="errors_or_low_recall"
            /></ElSelect>
          </div>
          <ElTable :data="resultData?.items || []" v-loading="detailLoading"
            ><ElTableColumn prop="query" label="问题" min-width="240" /><ElTableColumn
              prop="generated_answer"
              label="生成答案"
              min-width="280"
            /><ElTableColumn label="检索指标" min-width="220"
              ><template #default="{ row }"
                ><span
                  v-for="(value, key) in numericMetrics(row.metrics)"
                  :key="key"
                  class="metric-item"
                  >{{ key }}: {{ metric(Number(value)) }}</span
                ></template
              ></ElTableColumn
            ><ElTableColumn label="答案评判" min-width="180"
              ><template #default="{ row }">{{
                row.metrics?.reasoning || score(Number(row.metrics?.answer_score))
              }}</template></ElTableColumn
            ></ElTable
          ><ElPagination
            class="pager"
            layout="total, prev, pager, next"
            :total="resultData?.pagination.total || 0"
            :page-size="20"
            @current-change="loadResults" /></ElTabPane
      ></ElTabs>
    </ElDrawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox, type UploadFile } from "element-plus";
import {
  DataAnalysis,
  Delete,
  DocumentChecked,
  MoreFilled,
  UploadFilled,
} from "@element-plus/icons-vue";
import KnowledgeBaseAPI, {
  type EvaluationDataset,
  type EvaluationDatasetDetail,
  type EvaluationRun,
  type EvaluationRunResults,
} from "@/api/module_knowledge/knowledge_base";
import ModelProviderAPI from "@/api/module_model_provider/model_provider";

const props = defineProps<{ kbId: string }>();
const loading = ref(false),
  submitting = ref(false),
  errorMessage = ref("");
const datasets = ref<EvaluationDataset[]>([]),
  runs = ref<EvaluationRun[]>([]);
const uploadVisible = ref(false),
  generateVisible = ref(false),
  runVisible = ref(false);
const detailVisible = ref(false),
  detailLoading = ref(false),
  detailTab = ref("questions");
const detailDataset = ref<EvaluationDatasetDetail>(),
  resultData = ref<EvaluationRunResults>();
const selectedRunId = ref(""),
  resultFilter = ref("all"),
  chatModels = ref<{ label: string; value: string }[]>([]);
const uploadFile = ref<File>(),
  graphIndexedChunks = ref(0);
let refreshTimer = 0,
  detailTimer = 0;
const uploadForm = reactive({ name: "", description: "" });
const defaultName = () =>
  `Test-${new Date().toISOString().slice(0, 10)}-${Math.random().toString(36).slice(2, 6)}`;
const generateForm = reactive({
  name: defaultName(),
  description: "",
  count: 10,
  neighbors_count: 1,
  concurrency_count: 10,
  generation_mode: "vector" as "vector" | "graph_enhanced",
  graph_expand_top_k: 1,
  llm_model_spec: "",
});
const runForm = reactive({ name: "", dataset_id: "", answer_llm: "", judge_llm: "" });
const completedDatasets = computed(() =>
  datasets.value.filter((item) => statusOf(item) === "completed")
);
const selectedRunDataset = computed(() =>
  datasets.value.find((item) => item.dataset_id === runForm.dataset_id)
);
const datasetRuns = computed(() =>
  runs.value.filter((item) => item.dataset_id === detailDataset.value?.dataset_id)
);
const runHint = computed(() =>
  !selectedRunDataset.value?.has_gold_answers
    ? "当前基准仅执行检索评估，无需选择模型。"
    : runForm.answer_llm && runForm.judge_llm
      ? "将同时执行检索评估和答案评估。"
      : !runForm.answer_llm && !runForm.judge_llm
        ? "不选择模型时仅执行检索评估。"
        : "答案生成模型和答案评判模型需要同时选择。"
);
const statusOf = (item: EvaluationDataset) => item.build_metadata?.status || "completed";
const isDatasetBuilding = (item: EvaluationDataset) =>
  ["pending", "running"].includes(statusOf(item));
const isDatasetViewable = (item: EvaluationDataset) =>
  ["completed", "failed"].includes(statusOf(item));
const statusText = (value: string) =>
  ({ pending: "等待中", running: "运行中", completed: "已完成", failed: "失败", paused: "已暂停" })[
    value
  ] || value;
const statusType = (value: string) =>
  value === "completed"
    ? "success"
    : value === "failed"
      ? "danger"
      : value === "running"
        ? "primary"
        : "warning";
const datasetProgress = (item: EvaluationDataset) =>
  Math.max(0, Math.min(100, Math.round(Number(item.build_metadata?.progress || 0))));
const datasetMessage = (item: EvaluationDataset) =>
  item.build_metadata?.error_message || item.build_metadata?.message || statusText(statusOf(item));
const runProgress = (run: EvaluationRun) =>
  Number.isFinite(run.progress)
    ? Math.round(run.progress!)
    : run.total_items
      ? Math.round((Number(run.completed_items || 0) / run.total_items) * 100)
      : 0;
const metric = (value?: number) => (Number.isFinite(value) ? Number(value).toFixed(2) : "-");
const score = (value?: number) =>
  Number.isFinite(value) ? `${(Number(value) * 100).toFixed(1)}%` : "-";
const formatTime = (value?: string) => (value ? new Date(value).toLocaleString("zh-CN") : "-");
const datasetName = (id?: string) =>
  datasets.value.find((item) => item.dataset_id === id)?.name || "关联基准已删除";
const numericMetrics = (metrics?: Record<string, number | string>) =>
  Object.fromEntries(
    Object.entries(metrics || {}).filter(([, value]) => typeof value === "number")
  );
function syncPolling() {
  window.clearInterval(refreshTimer);
  if (datasets.value.some(isDatasetBuilding) || runs.value.some((run) => run.status === "running"))
    refreshTimer = window.setInterval(() => void loadOverview(true), 3000);
}
async function loadOverview(silent = false) {
  if (!props.kbId) return;
  if (!silent) loading.value = true;
  try {
    const [a, b] = await Promise.all([
      KnowledgeBaseAPI.listEvaluationDatasets(props.kbId),
      KnowledgeBaseAPI.listEvaluationRuns(props.kbId),
    ]);
    datasets.value = a.data.data || [];
    runs.value = b.data.data || [];
    errorMessage.value = "";
  } catch (error) {
    if (!silent) errorMessage.value = error instanceof Error ? error.message : "评估数据加载失败";
  } finally {
    if (!silent) loading.value = false;
    syncPolling();
  }
}
function handleCreateCommand(command: string) {
  if (command === "generate") generateVisible.value = true;
}
function onUploadChange(file: UploadFile) {
  if (!file.name.endsWith(".jsonl") || (file.size || 0) >= 100 * 1024 * 1024) {
    ElMessage.error("仅支持 100MB 以内的 JSONL 文件");
    uploadFile.value = undefined;
    return;
  }
  uploadFile.value = file.raw;
  if (!uploadForm.name) uploadForm.name = file.name.replace(/\.jsonl$/i, "");
}
async function submitUpload() {
  if (!uploadForm.name.trim() || !uploadFile.value)
    return ElMessage.warning("请填写名称并选择 JSONL 文件");
  submitting.value = true;
  try {
    const body = new FormData();
    body.append("file", uploadFile.value);
    body.append("name", uploadForm.name.trim());
    body.append("description", uploadForm.description);
    await KnowledgeBaseAPI.uploadEvaluationDataset(props.kbId, body);
    ElMessage.success("上传成功");
    uploadVisible.value = false;
    await loadOverview();
  } finally {
    submitting.value = false;
  }
}
async function loadModels() {
  if (chatModels.value.length) return;
  const response = await ModelProviderAPI.getModelsGroupByProvider("chat");
  chatModels.value = (response.data.data || []).flatMap((group) =>
    group.models.map((model) => ({
      label: `${group.provider_id} / ${model.display_name || model.model_id}`,
      value: `${group.provider_id}:${model.model_id}`,
    }))
  );
}
async function prepareGenerate() {
  Object.assign(generateForm, {
    name: defaultName(),
    description: "",
    count: 10,
    neighbors_count: 1,
    concurrency_count: 10,
    generation_mode: "vector",
    graph_expand_top_k: 1,
  });
  await Promise.all([
    loadModels(),
    KnowledgeBaseAPI.getGraphBuildStatus(props.kbId)
      .then(
        (response) => (graphIndexedChunks.value = Number(response.data.data?.indexed_chunks || 0))
      )
      .catch(() => (graphIndexedChunks.value = 0)),
  ]);
}
async function submitGenerate() {
  if (!generateForm.name.trim() || !generateForm.llm_model_spec)
    return ElMessage.warning("请填写名称并选择 LLM 模型");
  submitting.value = true;
  try {
    await KnowledgeBaseAPI.generateEvaluationDataset(props.kbId, {
      ...generateForm,
      name: generateForm.name.trim(),
    });
    ElMessage.success("生成任务已提交");
    generateVisible.value = false;
    await loadOverview();
  } finally {
    submitting.value = false;
  }
}
async function prepareRun() {
  runForm.name = `eval-${new Date().toISOString().slice(0, 10).replaceAll("-", "")}-${Math.random().toString(36).slice(2, 8)}`;
  runForm.dataset_id = completedDatasets.value[0]?.dataset_id || "";
  runForm.answer_llm = "";
  runForm.judge_llm = "";
  await loadModels();
}
async function submitRun() {
  if (!runForm.name.trim() || !runForm.dataset_id)
    return ElMessage.warning("请填写名称并选择评估基准");
  if (Boolean(runForm.answer_llm) !== Boolean(runForm.judge_llm))
    return ElMessage.warning("答案生成模型和答案评判模型需要同时选择");
  submitting.value = true;
  try {
    await KnowledgeBaseAPI.runEvaluation(props.kbId, {
      dataset_id: runForm.dataset_id,
      name: runForm.name.trim(),
      model_config: {
        answer_llm: selectedRunDataset.value?.has_gold_answers ? runForm.answer_llm : "",
        judge_llm: selectedRunDataset.value?.has_gold_answers ? runForm.judge_llm : "",
      },
    });
    ElMessage.success("评估任务已开始");
    runVisible.value = false;
    await loadOverview();
  } finally {
    submitting.value = false;
  }
}
async function datasetAction(command: string, dataset: EvaluationDataset) {
  if (command === "resume") {
    await KnowledgeBaseAPI.resumeEvaluationDataset(props.kbId, dataset.dataset_id);
    ElMessage.success("已继续生成评估基准");
    await loadOverview();
  } else if (command === "download") await downloadDataset(dataset);
  else if (command === "delete") {
    await ElMessageBox.confirm(
      `“${dataset.name}”及其题目将被删除，此操作无法恢复。`,
      "删除评估基准",
      { type: "warning" }
    );
    await KnowledgeBaseAPI.deleteEvaluationDataset(dataset.dataset_id);
    ElMessage.success("评估基准已删除");
    await loadOverview();
  }
}
async function downloadDataset(dataset: EvaluationDataset) {
  const response = await KnowledgeBaseAPI.downloadEvaluationDataset(dataset.dataset_id);
  const url = URL.createObjectURL(response.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${dataset.name}.jsonl`;
  link.click();
  URL.revokeObjectURL(url);
}
async function deleteRun(run: EvaluationRun) {
  await ElMessageBox.confirm("删除后无法恢复。", "删除评估记录", { type: "warning" });
  await KnowledgeBaseAPI.deleteEvaluationRun(props.kbId, run.run_id);
  ElMessage.success("评估记录已删除");
  await loadOverview();
}
async function openDataset(dataset: EvaluationDataset) {
  detailVisible.value = true;
  detailTab.value = "questions";
  await loadDatasetDetail(1, dataset.dataset_id);
}
async function openRun(run: EvaluationRun) {
  const dataset = datasets.value.find((item) => item.dataset_id === run.dataset_id);
  if (!dataset) return;
  detailVisible.value = true;
  detailTab.value = "results";
  selectedRunId.value = run.run_id;
  await loadDatasetDetail(1, dataset.dataset_id);
  await loadResults(1);
  startDetailPolling();
}
async function loadDatasetDetail(page = 1, datasetId = detailDataset.value?.dataset_id) {
  if (!datasetId) return;
  detailLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getEvaluationDataset(props.kbId, datasetId, page, 50);
    detailDataset.value = response.data.data;
  } finally {
    detailLoading.value = false;
  }
}
async function loadResults(page = 1) {
  if (!selectedRunId.value) return;
  detailLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getEvaluationRunResults(
      props.kbId,
      selectedRunId.value,
      { page, pageSize: 20, resultFilter: resultFilter.value }
    );
    resultData.value = response.data.data;
  } finally {
    detailLoading.value = false;
  }
}
function startDetailPolling() {
  stopDetailPolling();
  if (runs.value.find((item) => item.run_id === selectedRunId.value)?.status === "running")
    detailTimer = window.setInterval(async () => {
      await loadOverview(true);
      await loadResults(resultData.value?.pagination.current_page || 1);
      if (runs.value.find((item) => item.run_id === selectedRunId.value)?.status !== "running")
        stopDetailPolling();
    }, 3000);
}
function stopDetailPolling() {
  window.clearInterval(detailTimer);
  detailTimer = 0;
}
onMounted(() => void loadOverview());
onBeforeUnmount(() => {
  window.clearInterval(refreshTimer);
  stopDetailPolling();
});
</script>

<style scoped lang="scss">
.evaluation-workspace {
  flex: 1;
  box-sizing: border-box;
  width: 100%;
  max-width: 1000px;
  min-height: 0;
  margin: 0 auto;
  padding: 20px 4px 48px;
  overflow-y: auto;
}
.evaluation-section + .evaluation-section {
  margin-top: 36px;
}
.section-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 14px;
}
.section-header h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 17px;
}
.section-header p {
  margin: 6px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.list-card :deep(.el-card__body) {
  padding: 0;
}
.list-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 48px;
  align-items: center;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.list-row:last-child {
  border-bottom: 0;
}
.row-main {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 14px;
  padding: 14px 8px 14px 16px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.row-main:disabled {
  cursor: not-allowed;
  opacity: 0.65;
}
.row-icon {
  width: 28px;
  color: var(--el-color-primary);
}
.row-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
}
.row-copy strong,
.row-copy small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.row-copy small,
.row-meta,
.run-score small {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.row-tags {
  display: flex;
  gap: 5px;
}
.row-meta {
  text-align: right;
  white-space: nowrap;
}
.run-score {
  display: grid;
  grid-template-columns: auto auto;
  gap: 3px 10px;
  font-variant-numeric: tabular-nums;
}
.progress {
  display: flex;
  align-items: center;
  gap: 8px;
}
.progress :deep(.el-progress) {
  width: 110px;
}
.progress small {
  max-width: 220px;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 16px;
}
.form-grid :deep(.el-select),
.form-grid :deep(.el-input-number) {
  width: 100%;
}
.form-tip {
  margin-top: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.upload-icon {
  width: 42px;
}
.result-toolbar {
  display: flex;
  gap: 12px;
  margin-bottom: 14px;
}
.metric-item {
  display: inline-block;
  margin-right: 10px;
}
.pager {
  justify-content: flex-end;
  margin-top: 16px;
}
@media (max-width: 760px) {
  .section-header {
    flex-direction: column;
  }
  .row-main {
    grid-template-columns: 30px minmax(0, 1fr);
  }
  .row-tags,
  .row-meta,
  .run-score {
    display: none;
  }
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
