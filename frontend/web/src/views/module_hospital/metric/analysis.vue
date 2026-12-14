<template>
  <section v-loading="loading">
    <div class="actions">
      <ElButton v-if="selected" @click="back">选择运行</ElButton>
      <ElButton @click="refresh">刷新</ElButton>
    </div>
    <p v-if="failed" role="alert">分析数据加载失败，请刷新重试。</p>
    <template v-else-if="!selected">
      <p v-if="!runs.length && !loading">暂无可分析的成功运行。</p>
      <ul>
        <li v-for="row in runs" :key="row.id">
          <ElButton link type="primary" @click="selectRun(row)"
            >运行 #{{ row.id }} · 快照 #{{ row.snapshot_id }}</ElButton
          >
          <p>
            口径第 {{ row.version_number }} 版 · {{ row.parameters.starts_on }} 至
            {{ row.parameters.ends_on }} · 截止 {{ row.parameters.cutoff }}
          </p>
        </li>
      </ul>
      <div v-if="offset || more" class="actions">
        <ElButton :disabled="!offset" @click="loadRuns(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!more" @click="loadRuns(offset + 50)">下一页</ElButton>
      </div>
    </template>
    <template v-else-if="summary">
      <h3>运行 #{{ selected }} · {{ periods[summary.parameters.period] }}度统计</h3>
      <p>
        {{ summary.parameters.starts_on }} 至 {{ summary.parameters.ends_on }} · 截止
        {{ summary.parameters.cutoff }} · {{ summary.parameters.timezone }}
      </p>
      <p v-if="summary.restricted">当前结果仅覆盖账号获准查看的历史组织范围。</p>
      <p v-if="summary.items.some((row) => row.suppressed)" role="status">
        包含受保护小样本的汇总已隐藏数值。
      </p>
      <ElSelect v-model="dimension" aria-label="统计维度" class="dimension" @change="loadSummary">
        <ElOption
          v-for="value in summary.dimensions"
          :key="value"
          :value="value"
          :label="labels[value]"
        />
      </ElSelect>
      <ul>
        <li v-for="row in summary.items" :key="row.key">
          <strong>{{ groupName(row) }}</strong>
          <p v-if="row.suppressed">小样本保护</p>
          <template v-else>
            <p v-if="summary.kind === 'ratio'">
              分子 {{ row.numerator }} · 分母 {{ row.denominator }}
            </p>
            <p>结果 {{ row.value ?? "无结果" }} {{ row.unit }}</p>
          </template>
          <ElButton v-if="row.can_drill" link type="primary" @click="drill(row)"
            >查看分工明细</ElButton
          >
        </li>
      </ul>
    </template>
    <ElDialog
      v-model="detailOpen"
      title="快照分工明细"
      width="min(94vw, 700px)"
      append-to-body
      destroy-on-close
    >
      <section v-if="group" v-loading="detailLoading">
        <p>{{ groupName(group) }}</p>
        <p v-if="detailFailed" role="alert">
          明细加载失败。<ElButton link @click="loadDetails(detailOffset)">重试</ElButton>
        </p>
        <ElButton
          v-if="group.can_export && !detailFailed && detailRows.length"
          :disabled="exporting"
          @click="exportDetails"
          >导出明细 CSV</ElButton
        >
        <ul>
          <li v-for="item in detailRows" :key="item.reference">
            <strong>{{
              [item.campus, item.department].filter(Boolean).join(" · ") || "全院"
            }}</strong>
            <p>{{ item.reference }} · {{ item.period }}</p>
            <p v-if="item.denominator != null">
              分子 {{ item.numerator }} · 分母 {{ item.denominator }}
            </p>
            <p>结果 {{ item.value ?? "无结果" }} {{ summary?.unit }}</p>
          </li>
        </ul>
        <div v-if="detailOffset || detailMore" class="actions">
          <ElButton
            :disabled="!detailOffset || detailLoading"
            @click="loadDetails(detailOffset - 50)"
            >上一页</ElButton
          >
          <ElButton :disabled="!detailMore || detailLoading" @click="loadDetails(detailOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </section>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { request } from "@utils";
import { api } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import { periods, type Page } from "./types";

const labels = {
  overall: "整体汇总",
  campus: "按院区",
  department: "按科室",
  campus_department: "按院区与科室",
};
type Dimension = keyof typeof labels;
type Parameters = {
  period: keyof typeof periods;
  starts_on: string;
  ends_on: string;
  cutoff: string;
  timezone: string;
};
type Run = { id: number; snapshot_id: number; version_number: number; parameters: Parameters };
type Group = {
  key: string;
  campus: string | null;
  department: string | null;
  numerator: number | null;
  denominator: number | null;
  value: string | null;
  unit: string;
  suppressed: boolean;
  can_drill: boolean;
  can_export: boolean;
};
type Summary = {
  items: Group[];
  parameters: Parameters;
  dimensions: Dimension[];
  restricted: boolean;
  kind: "count" | "ratio";
  unit: string;
};
type Detail = Pick<Group, "campus" | "department" | "numerator" | "denominator" | "value"> & {
  period: string;
  reference: string;
};

const props = defineProps<{ definitionId: number; initialRunId?: number }>();
const path = "/metrics/" + props.definitionId + "/analysis/runs";
const runs = ref<Run[]>([]);
const selected = ref<number | undefined>(props.initialRunId);
const summary = ref<Summary>();
const dimension = ref<Dimension>("overall");
const offset = ref(0);
const more = ref(false);
const failed = ref(false);
const loading = ref(false);
const detailOpen = ref(false);
const detailLoading = ref(false);
const detailFailed = ref(false);
const detailOffset = ref(0);
const detailMore = ref(false);
const detailRows = ref<Detail[]>([]);
const group = ref<Group>();
const exporting = ref(false);
let sequence = 0;
let detailSequence = 0;

function groupName(row: Group) {
  return [row.campus, row.department].filter(Boolean).join(" · ") || labels[dimension.value];
}

async function loadRuns(start: number) {
  const current = ++sequence;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Run>>(path, { params: { offset: start } });
    if (current !== sequence) return;
    runs.value = result.items;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    if (current === sequence) failed.value = true;
  } finally {
    if (current === sequence) loading.value = false;
  }
}

async function loadSummary() {
  if (!selected.value) return;
  const current = ++sequence;
  loading.value = true;
  failed.value = false;
  detailOpen.value = false;
  try {
    const result = await api<Summary>(path + "/" + selected.value, {
      params: { dimension: dimension.value },
    });
    if (current === sequence) summary.value = result;
  } catch {
    if (current === sequence) {
      summary.value = undefined;
      failed.value = true;
    }
  } finally {
    if (current === sequence) loading.value = false;
  }
}

function selectRun(row: Run) {
  selected.value = row.id;
  dimension.value = "overall";
  summary.value = undefined;
  void loadSummary();
}

function back() {
  selected.value = undefined;
  detailOpen.value = false;
  void loadRuns(offset.value);
}

function refresh() {
  if (selected.value) void loadSummary();
  else void loadRuns(offset.value);
}

function drill(row: Group) {
  group.value = row;
  detailRows.value = [];
  detailOffset.value = 0;
  detailMore.value = false;
  detailOpen.value = true;
  void loadDetails(0);
}

async function loadDetails(start: number) {
  if (!selected.value || !group.value) return;
  const current = ++detailSequence;
  detailLoading.value = true;
  detailFailed.value = false;
  try {
    const page = await api<Page<Detail>>(path + "/" + selected.value + "/details", {
      params: { dimension: dimension.value, group: group.value.key, offset: start },
    });
    if (current !== detailSequence) return;
    detailRows.value = page.items;
    detailOffset.value = start;
    detailMore.value = page.has_more;
  } catch {
    if (current === detailSequence) {
      detailRows.value = [];
      detailFailed.value = true;
    }
  } finally {
    if (current === detailSequence) detailLoading.value = false;
  }
}

async function exportDetails() {
  const id = selected.value;
  const selectedGroup = group.value;
  const currentDimension = dimension.value;
  if (!id || !selectedGroup || exporting.value) return;
  const reason = await actionReason("导出明细 CSV", "填写此次导出的用途", 600);
  if (
    !reason ||
    selectedGroup !== group.value ||
    selected.value !== id ||
    dimension.value !== currentDimension ||
    !detailOpen.value
  )
    return;
  exporting.value = true;
  try {
    const result = await request<Blob>({
      url: "/hospital" + path + "/" + id + "/export",
      method: "post",
      params: { dimension: currentDimension, group: selectedGroup.key },
      data: { reason },
      responseType: "blob",
    });
    const href = URL.createObjectURL(result.data);
    const link = document.createElement("a");
    link.href = href;
    link.download = "metric-details-" + id + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 30_000);
  } catch {
    // The request client displays the authorization or download error.
  } finally {
    exporting.value = false;
  }
}

onMounted(refresh);
</script>

<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.actions :deep(.el-button) {
  margin: 0;
}
ul {
  padding: 0;
  list-style: none;
}
li {
  padding: 0.55rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
p {
  margin: 0.5rem 0;
}
.dimension {
  width: min(100%, 16rem);
}
</style>
