<template>
  <section v-loading="loading" class="panel">
    <p v-if="failed" role="alert">
      填报与审核记录加载失败。<ElButton link @click="load">重试</ElButton>
    </p>
    <template v-if="workflow">
      <div class="actions">
        <ElTag>{{ itemStates[workflow.state] }}</ElTag>
        <ElButton
          v-for="action in workflow.actions"
          :key="action"
          :disabled="saving || loading"
          @click="act(action)"
          >{{ itemActions[action] }}</ElButton
        >
      </div>
      <div class="actions">
        <h4>指标值及来源</h4>
        <ElButton v-if="workflow.can_fill_metrics" link type="primary" @click="showMetric('manual')"
          >填报指标</ElButton
        >
        <ElButton v-if="workflow.can_fill_metrics" link type="primary" @click="showMetric('csv')"
          >导入 CSV</ElButton
        >
        <ElButton v-if="workflow.can_fill_metrics" link type="primary" @click="openRuns"
          >引用正式运行</ElButton
        >
        <ElCheckbox v-model="allVersions" @change="loadMetrics(0)">显示历史版本</ElCheckbox>
      </div>
      <ElForm v-if="mode" label-position="top" :disabled="saving" @submit.prevent="saveMetric">
        <div v-if="mode === 'manual'" class="fields">
          <ElFormItem label="指标编码"
            ><ElInput v-model="reading.code" maxlength="64"
          /></ElFormItem>
          <ElFormItem label="数值"
            ><ElInput v-model="reading.value" inputmode="decimal" maxlength="24"
          /></ElFormItem>
          <ElFormItem label="单位"><ElInput v-model="reading.unit" maxlength="40" /></ElFormItem>
          <ElFormItem label="口径标识"
            ><ElInput v-model="reading.definition" maxlength="100"
          /></ElFormItem>
          <ElFormItem label="数据截止日"
            ><ElDatePicker v-model="reading.cutoff" type="date" value-format="YYYY-MM-DD"
          /></ElFormItem>
        </div>
        <ElFormItem v-else label="UTF-8 CSV 文件">
          <input type="file" accept=".csv,text/csv" @change="chooseCsv" />
          <p>
            表头顺序为 指标编码、数值、单位、口径标识、截止日期。每次最多导入 100
            条，同批使用所选来源。
          </p>
        </ElFormItem>
        <ElFormItem label="固定档案来源">
          <ElButton @click="pickerOpen = true">选取档案来源</ElButton>
          <span v-if="source"
            >{{ source.title }} · 第 {{ source.version_no }} 版{{
              source.page_label ? " · " + source.page_label : ""
            }}</span
          >
        </ElFormItem>
        <div class="actions">
          <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!source">{{
            mode === "csv" ? "导入指标值" : "保存指标值"
          }}</ElButton>
          <ElButton @click="mode = undefined">取消</ElButton>
        </div>
      </ElForm>
      <p v-if="!metrics.length">本条目暂无指标值。</p>
      <ul v-else class="history">
        <li v-for="metric in metrics" :key="metric.id">
          <strong>{{ metric.code }} · 第 {{ metric.version }} 版</strong>
          <p>
            {{ metric.value !== null ? metric.value + " " + metric.unit : "来源当前不可访问" }} ·
            口径 {{ metric.definition }} · 截止 {{ metric.cutoff }}
          </p>
          <p v-if="metric.source">
            <ElButton v-if="links" link @click="links.archive(metric.source.version_id)"
              >打开来源档案</ElButton
            >
            {{ metric.source.title }} · 来源第 {{ metric.source.version_no }} 版{{
              metric.source.location?.page_label ? " · " + metric.source.location.page_label : ""
            }}
          </p>
          <p v-if="metric.run_source">
            <ElButton
              v-if="links && metric.run_source.definition_id"
              link
              @click="links.metric(metric.run_source)"
              >查看正式运行</ElButton
            >
            运行 #{{ metric.run_source.run_id }} · 批次 #{{ metric.run_source.batch_id }} · 快照 #{{
              metric.run_source.snapshot_id
            }}
          </p>
          <p>
            {{
              metric.origin === "run"
                ? "正式运行"
                : metric.origin === "csv"
                  ? "CSV 导入"
                  : "人工填报"
            }}
            ·
            {{ metric.reviewed_at ? "已科室审核" : "待科室审核" }}
          </p>
        </li>
      </ul>
      <div v-if="metricOffset || metricMore" class="actions">
        <ElButton :disabled="!metricOffset" @click="loadMetrics(metricOffset - 50)"
          >上一页</ElButton
        >
        <ElButton :disabled="!metricMore" @click="loadMetrics(metricOffset + 50)">下一页</ElButton>
      </div>
      <h4>提交与审核记录</h4>
      <p v-if="!workflow.history.length">暂无办理记录。</p>
      <ul v-else class="history">
        <li v-for="event in workflow.history" :key="event.id">
          <strong>{{ itemActions[event.action] }} · 修订 {{ event.revision }}</strong>
          <p>
            #{{ event.actor_id }} · {{ new Date(event.created_at).toLocaleString() }} ·
            {{ event.reason }}
          </p>
          <ElButton
            v-if="event.action === 'submit'"
            link
            type="primary"
            @click="viewSubmission(event.id)"
            >查看提交快照</ElButton
          >
        </li>
      </ul>
    </template>
    <ElDialog v-model="runsOpen" title="引用正式指标运行" width="min(94vw, 700px)" append-to-body>
      <div v-loading="runsLoading">
        <p v-if="runsFailed" role="alert">
          正式运行加载失败。<ElButton link @click="loadRuns()">重试</ElButton>
        </p>
        <p v-else-if="!runs.length">本页没有符合本轮截止日、密级和查看权限的正式运行。</p>
        <ul v-else class="history">
          <li v-for="run in runs" :key="run.run_id">
            <strong>{{ run.code }} · {{ run.name }}</strong>
            <p>
              {{ run.starts_on }} 至 {{ run.ends_on }} · {{ run.value }} {{ run.unit }} · 截止
              {{ run.cutoff }}
            </p>
            <p>
              运行 #{{ run.run_id }} · 口径第 {{ run.version_number }} 版 · 快照 #{{
                run.snapshot_id
              }}
            </p>
            <ElButton :disabled="saving" @click="linkRun(run.run_id)"
              >引用运行 #{{ run.run_id }}</ElButton
            >
          </li>
        </ul>
        <ElButton v-if="runCursor" :disabled="runsLoading || saving" @click="loadRuns(runCursor)"
          >下一页</ElButton
        >
      </div>
    </ElDialog>
    <EvidencePicker v-model="pickerOpen" @select="source = $event" />
    <ElDialog
      v-model="snapshotOpen"
      title="条目提交快照"
      append-to-body
      width="min(94vw, 720px)"
      destroy-on-close
    >
      <template v-if="snapshot">
        <p>
          提交修订 {{ snapshot.revision }} · {{ snapshot.conclusion }} ·
          {{ snapshot.conclusion_note }}
        </p>
        <h4>固定档案证据</h4>
        <p v-if="!snapshot.evidence.length">本次提交没有已确认材料。</p>
        <ul v-else class="history">
          <li v-for="proof in snapshot.evidence" :key="proof.id">
            {{
              proof.source
                ? proof.source.title + " · 第 " + proof.source.version_no + " 版"
                : "来源当前不可访问"
            }}
          </li>
        </ul>
        <h4>固定指标版本</h4>
        <p v-if="!snapshot.metrics.length">本次提交没有指标值。</p>
        <ul v-else class="history">
          <li v-for="metric in snapshot.metrics" :key="metric.id">
            {{ metric.code }} · 第 {{ metric.version }} 版 ·
            {{ metric.value ?? "来源当前不可访问" }}
            <p v-if="metric.run_source">
              <ElButton
                v-if="links && metric.run_source.definition_id"
                link
                @click="links.metric(metric.run_source)"
                >查看正式运行</ElButton
              >
              {{ metric.unit }} · {{ metric.definition }} · 截止 {{ metric.cutoff }} · 运行 #{{
                metric.run_source.run_id
              }}
              · 快照 #{{ metric.run_source.snapshot_id }}
            </p>
            <p v-if="metric.source">
              {{ metric.source.title }} · {{ metric.unit }} · {{ metric.definition }}
            </p>
          </li>
        </ul>
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { inject, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../archive/intake";
import EvidencePicker from "../archive/evidence-picker.vue";
import type { EvidenceSource } from "../archive/search-types";
import {
  actionReason,
  itemActions,
  itemStates,
  type ItemState,
  type ReviewEvent,
} from "./review-ui";
import type { Page } from "./types";

import { portalLinks, type RunSource } from "../portal-links";

type FormalRun = RunSource & {
  batch_id: number;
  version_number: number;
  code: string;
  name: string;
  starts_on: string;
  ends_on: string;
  cutoff: string;
  value: string;
  unit: string;
};
type Metric = {
  id: number;
  code: string;
  version: number;
  value: string | null;
  unit: string;
  cutoff: string;
  definition: string;
  origin: "csv" | "manual" | "run";
  run_source?: FormalRun | null;
  reviewed_at: string | null;
  source: (EvidenceSource & { location?: { page_label: string } }) | null;
};
type Workflow = {
  state: ItemState;
  revision: number;
  actions: string[];
  can_fill_metrics: boolean;
  history: ReviewEvent[];
};
type Snapshot = ReviewEvent & {
  conclusion: string;
  conclusion_note: string;
  metrics: Metric[];
  evidence: { id: number; source: EvidenceSource | null }[];
};
const props = defineProps<{ path: string }>();
const emit = defineEmits<{ change: [] }>();
const links = inject(portalLinks);
const workflow = ref<Workflow>();
const runsOpen = ref(false);
const runsLoading = ref(false);
const runsFailed = ref(false);
const runs = ref<FormalRun[]>([]);
const runCursor = ref<number>();
async function loadRuns(before?: number) {
  runsLoading.value = true;
  runsFailed.value = false;
  try {
    const response = await api<{ items: FormalRun[]; before: number | null }>(
      props.path + "/metrics/official",
      { params: { before } }
    );
    runs.value = response.items;
    runCursor.value = response.before ?? undefined;
  } catch {
    runs.value = [];
    runCursor.value = undefined;
    runsFailed.value = true;
  } finally {
    runsLoading.value = false;
  }
}
function openRuns() {
  mode.value = undefined;
  runsOpen.value = true;
  void loadRuns();
}
async function linkRun(runId: number) {
  if (!workflow.value || saving.value) return;
  saving.value = true;
  try {
    await api(props.path + "/metrics/official", {
      method: "post",
      data: { revision: workflow.value.revision, run_id: runId },
    });
    runsOpen.value = false;
    emit("change");
  } catch {
    await loadRuns();
  } finally {
    await load();
    saving.value = false;
  }
}
const metrics = ref<Metric[]>([]);
const allVersions = ref(false);
const metricOffset = ref(0);
const metricMore = ref(false);
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
const mode = ref<"manual" | "csv">();
const pickerOpen = ref(false);
const source = ref<EvidenceSource>();
const snapshotOpen = ref(false);
const snapshot = ref<Snapshot>();
const reading = reactive({ code: "", value: "", unit: "", definition: "", cutoff: "" });
const csvText = ref("");
let metricsRequest = 0;
let fileRequest = 0;

async function loadMetrics(offset: number) {
  const request = ++metricsRequest;
  try {
    const response = await api<Page<Metric>>(props.path + "/metrics", {
      params: { offset, history: allVersions.value },
    });
    if (request !== metricsRequest) return;
    metrics.value = response.items;
    metricOffset.value = offset;
    metricMore.value = response.has_more;
  } catch {
    if (request === metricsRequest) failed.value = true;
  }
}
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    const [row] = await Promise.all([api<Workflow>(props.path + "/workflow"), loadMetrics(0)]);
    workflow.value = row;
  } catch {
    workflow.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
function showMetric(value: "manual" | "csv") {
  mode.value = value;
  source.value = undefined;
  csvText.value = "";
  fileRequest++;
}
async function chooseCsv(event: Event) {
  const request = ++fileRequest;
  const file = (event.target as HTMLInputElement).files?.[0];
  csvText.value = "";
  if (!file) return;
  if (file.size > 65_536) {
    ElMessage.warning("CSV 文件须在 64 KB 以内。");
    return;
  }
  const body = await file.text();
  if (request === fileRequest) csvText.value = body;
}
async function saveMetric() {
  if (!workflow.value || !source.value || !mode.value || saving.value) return;
  const data = {
    revision: workflow.value.revision,
    source_version_id: source.value.version_id,
    chunk_key: source.value.chunk_key,
  };
  const imported = mode.value === "csv";
  if (imported ? !csvText.value : Object.values(reading).some((value) => !value.trim())) {
    ElMessage.warning("请补全指标字段或选择 CSV 文件。");
    return;
  }
  saving.value = true;
  try {
    await api(props.path + (imported ? "/metrics/import" : "/metrics"), {
      method: "post",
      data: { ...data, ...(imported ? { csv_text: csvText.value } : { reading }) },
    });
    mode.value = undefined;
    emit("change");
  } catch {
    // Leave the input available for correction.
  } finally {
    await load();
    saving.value = false;
  }
}
async function act(action: string) {
  const revision = workflow.value?.revision;
  if (revision == null || saving.value) return;
  const reason = await actionReason(itemActions[action] || "办理");
  if (!reason) return;
  saving.value = true;
  try {
    await api(props.path + "/workflow", { method: "post", data: { action, revision, reason } });
    emit("change");
  } catch {
    // A concurrent decision might change the available actions.
  } finally {
    await load();
    saving.value = false;
  }
}
async function viewSubmission(id: number) {
  try {
    snapshot.value = await api<Snapshot>(`${props.path}/submissions/${id}`);
    snapshotOpen.value = true;
  } catch {
    // The shared request client reports the error.
  }
}
onMounted(() => void load());
</script>

<style scoped>
.panel,
.history {
  display: grid;
  gap: 0.7rem;
}
.panel h4,
.panel p {
  margin: 0;
}
.actions,
.fields {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.fields :deep(.el-form-item) {
  flex: 1 1 12rem;
}
.history {
  margin: 0;
  padding-left: 1.25rem;
  overflow-wrap: anywhere;
}
</style>
