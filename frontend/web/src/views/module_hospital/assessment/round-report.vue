<template>
  <ElForm v-if="!fixed" label-position="top" @submit.prevent="load(0)">
    <ElFormItem label="选择已定稿轮次（最多 12 轮）">
      <ElSelect
        v-model="ids"
        multiple
        :multiple-limit="12"
        :disabled="loading"
        @change="report = undefined"
      >
        <ElOption
          v-for="row in reviewed"
          :key="row.id"
          :value="row.id"
          :label="'第 ' + row.number + ' 轮 · ' + row.cutoff"
        />
      </ElSelect>
    </ElFormItem>
    <ElButton native-type="submit" :disabled="!ids.length" :loading="loading"
      >查看定稿与趋势</ElButton
    >
  </ElForm>
  <p v-if="failed" role="alert">
    报告加载失败。<ElButton link @click="load(offset)">重试</ElButton>
  </p>
  <section v-if="report" v-loading="loading" class="report">
    <p>
      {{ report.standard.title }} · {{ report.standard.version
      }}<span v-if="report.common_scope"> · 局部复评共同范围</span>
    </p>
    <ElButton v-if="!fixed" :loading="exporting" @click="download">导出比较报告</ElButton>
    <p v-if="!report.items.length">所选轮次没有共同条目。</p>
    <ul v-else class="report-rows">
      <li v-for="row in report.items" :key="row.id">
        <strong>{{ row.code }} {{ row.title }}</strong>
        <div v-for="(round, index) in report.rounds" :key="round.id" class="reading">
          第 {{ round.number }} 轮 · 修订 {{ round.revision }}
          <span v-if="index"> · {{ labels[row.changes[index - 1] || ""] }}</span>
          <template v-if="row.readings[index]">
            · {{ conclusion(row.readings[index]?.conclusion ?? null) }}
            <span v-if="row.readings[index]?.responsibilities">
              · 主责 #{{ row.readings[index]?.responsibilities?.primary_id }}</span
            >
            <span v-for="issue in row.readings[index]?.issues" :key="issue.id">
              · 整改 #{{ issue.id }} {{ issueStates[issue.status] }}</span
            >
            <ElButton link type="primary" @click="openEntry(round.id, row, row.readings[index])"
              >查看定稿条目</ElButton
            >
          </template>
          <span v-else> · 未评估</span>
        </div>
      </li>
    </ul>
    <div>
      <ElButton :disabled="offset === 0 || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!report.has_more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>
  <ElDialog
    v-if="!fixed"
    v-model="snapshotOpen"
    title="定稿条目"
    append-to-body
    width="min(94vw, 640px)"
    destroy-on-close
  >
    <AssessmentSnapshot
      v-if="snapshotOpen && snapshotPath"
      :path="snapshotPath"
      :title="snapshotTitle"
    />
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api } from "../archive/intake";
import AssessmentSnapshot from "./snapshot.vue";
import { issueStates, type IssueState } from "./review-ui";
import type { Roles, Round, Standard } from "./types";

type Reading = {
  submission_id: number;
  conclusion: string | null;
  responsibilities: Roles | null;
  issues: { id: number; status: IssueState; revision: number }[];
};
type Row = {
  id: number;
  code: string;
  title: string;
  readings: (Reading | null)[];
  changes: string[];
};
type Report = {
  standard: Standard;
  rounds: Round[];
  common_scope: boolean;
  has_more: boolean;
  items: Row[];
};
const props = defineProps<{ path: string; rounds: Round[]; currentId?: number; fixed?: boolean }>();
const emit = defineEmits<{ select: [number, string] }>();
const reviewed = computed(() => props.rounds.filter((row) => row.status === "reviewed"));
const ids = ref<number[]>([]);
const report = ref<Report>();
const offset = ref(0);
const snapshotPath = ref("");
const snapshotTitle = ref("");
const snapshotOpen = ref(false);
const loading = ref(false);
const failed = ref(false);
const exporting = ref(false);
const labels: Record<string, string> = {
  unassessed: "未评估",
  not_applicable: "不适用",
  incomparable: "不可比",
  unchanged: "相同",
  improved: "等级提高",
  declined: "等级下降",
};
function conclusion(value: string | null) {
  const names: Record<string, string> = {
    not_applicable: "不适用",
    compliant: "符合",
    gap: "有差距",
    non_compliant: "不符合",
  };
  return value ? names[value] || value : "无结论";
}
function fetchReport(roundIds: number[], start: number) {
  return api<Report>(props.path + "/round-report", {
    params: { round_ids: roundIds, offset: start, assessed_only: props.fixed },
  });
}
async function load(start: number) {
  if (loading.value || !ids.value.length) return;
  loading.value = true;
  failed.value = false;
  try {
    report.value = await fetchReport(ids.value, start);
    offset.value = start;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
function openEntry(roundId: number, row: Row, reading?: Reading | null) {
  if (!reading) return;
  snapshotTitle.value = row.title;
  if (props.fixed) {
    emit("select", row.id, row.title);
    return;
  }
  snapshotPath.value = `${props.path}/rounds/${roundId}/nodes/${row.id}/submissions/${reading.submission_id}`;
  snapshotOpen.value = true;
}
async function download() {
  if (exporting.value || !report.value) return;
  exporting.value = true;
  try {
    const selected = report.value.rounds.map((row) => row.id);
    const first = await fetchReport(selected, 0);
    const items = [...first.items];
    let current = first;
    for (let start = 50; current.has_more; start += 50) {
      current = await fetchReport(selected, start);
      items.push(...current.items);
    }
    const blob = new Blob([JSON.stringify({ ...first, has_more: false, items }, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "轮次比较报告.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    failed.value = true;
  } finally {
    exporting.value = false;
  }
}
onMounted(() => {
  const current = reviewed.value.find((row) => row.id === props.currentId) || reviewed.value[0];
  if (current) {
    ids.value = [current.id];
    void load(0);
  }
});
</script>

<style scoped>
.report {
  display: grid;
  gap: 0.75rem;
  margin-top: 0.75rem;
}
.report > .el-button {
  justify-self: start;
}
.report-rows {
  list-style: none;
  padding: 0;
  margin: 0;
  display: grid;
  gap: 0.75rem;
}
.report-rows li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding-bottom: 0.5rem;
  overflow-wrap: anywhere;
}
.reading {
  margin-top: 0.25rem;
}
</style>
