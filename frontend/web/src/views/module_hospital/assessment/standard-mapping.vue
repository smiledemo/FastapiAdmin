<template>
  <section v-loading="loading" class="mapping">
    <div class="controls">
      <ElSelect
        v-model="mappingId"
        placeholder="选择已有映射"
        aria-label="已有映射"
        @change="openMapping"
      >
        <ElOption
          v-for="row in mappings"
          :key="row.id"
          :value="row.id"
          :label="'#' + row.id + ' · ' + row.title + ' · ' + row.version"
        />
      </ElSelect>
      <ElButton v-if="moreMappings" @click="listMappings(true)">更多映射</ElButton>
      <ElButton v-if="project.can_manage" @click="creating = !creating">提出映射</ElButton>
    </div>
    <ElForm v-if="creating" label-position="top" :disabled="loading" @submit.prevent="propose">
      <ElFormItem label="另一标准版本的项目">
        <ElSelect v-model="otherId" @change="resetDraft">
          <ElOption
            v-for="row in projects.filter((entry) => entry.standard.id !== project.standard.id)"
            :key="row.id"
            :value="row.id"
            :label="row.title + ' · ' + row.standard.version"
          />
        </ElSelect>
      </ElFormItem>
      <div v-if="otherId" class="controls">
        <ElSelect
          v-model="leftId"
          filterable
          remote
          reserve-keyword
          placeholder="搜索本项目条款"
          aria-label="本项目条款"
          :remote-method="(q: string) => search('left', q)"
          :loading="searching.left"
        >
          <ElOption v-for="row in nodes.left" :key="row.id" :value="row.id" :label="label(row)" />
        </ElSelect>
        <ElSelect
          v-model="rightId"
          filterable
          remote
          reserve-keyword
          placeholder="搜索另一项目条款"
          aria-label="另一项目条款"
          :remote-method="(q: string) => search('right', q)"
          :loading="searching.right"
        >
          <ElOption v-for="row in nodes.right" :key="row.id" :value="row.id" :label="label(row)" />
        </ElSelect>
        <ElButton :disabled="!leftId || !rightId" @click="addPair">添加映射</ElButton>
      </div>
      <ul v-if="draft.length">
        <li v-for="(pair, index) in draft" :key="pair.left.id">
          {{ label(pair.left) }} ↔ {{ label(pair.right) }}
          <ElButton link @click="draft.splice(index, 1)">移除</ElButton>
        </li>
      </ul>
      <ElButton type="primary" native-type="submit" :disabled="!draft.length || !otherId"
        >送独立复核</ElButton
      >
    </ElForm>
    <p v-if="failed" role="alert">映射或报告加载失败，请重试。</p>
    <template v-if="mapping">
      <p>
        {{ mapping.left_standard.version }} ↔ {{ mapping.right_standard.version }} ·
        {{ mapping.confirmation ? "已确认" : "待确认" }}
      </p>
      <p>{{ mapping.reason }}</p>
      <details>
        <summary>查看 {{ mapping.pairs.length }} 组条款映射</summary>
        <ul>
          <li v-for="pair in mapping.pairs" :key="pair.left.id">
            {{ label(pair.left) }} ↔ {{ label(pair.right) }}
          </li>
        </ul>
      </details>
      <ElButton v-if="mapping.can_confirm" type="primary" @click="confirm">确认映射</ElButton>
      <ElForm v-if="mapping.confirmation" class="controls" @submit.prevent="loadReport(0)">
        <ElSelect
          v-model="leftRound"
          aria-label="本项目轮次"
          placeholder="本项目定稿轮次"
          @change="report = undefined"
        >
          <ElOption
            v-for="row in project.rounds?.filter((entry) => entry.status === 'reviewed')"
            :key="row.id"
            :value="row.id"
            :label="roundLabel(row)"
          />
        </ElSelect>
        <ElSelect
          v-model="rightRound"
          aria-label="另一项目轮次"
          placeholder="另一项目定稿轮次"
          @change="report = undefined"
        >
          <ElOption
            v-for="row in otherRounds"
            :key="row.id"
            :value="row.id"
            :label="roundLabel(row)"
          />
        </ElSelect>
        <ElButton native-type="submit" :disabled="!leftRound || !rightRound">查看定稿对照</ElButton>
      </ElForm>
    </template>
    <template v-if="report">
      <p v-if="!report.items.length">所选轮次没有共同的已确认映射。</p>
      <ul v-else>
        <li v-for="row in report.items" :key="row.left.id">
          {{ label(row.left) }}（{{ row.left.conclusion || "未评估" }}）<br />
          {{ label(row.right) }}（{{ row.right.conclusion || "未评估" }}）<br />
          {{ transitions[row.change] }}
        </li>
      </ul>
      <div>
        <ElButton :disabled="!offset" @click="loadReport(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!report.has_more" @click="loadReport(offset + 50)">下一页</ElButton>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../archive/intake";
import { actionReason } from "./review-ui";
import type { Page, Project, Round, Standard } from "./types";

type Clause = { id: number; title: string; code: string };
type Pair = { left: Clause; right: Clause };
type MappingRow = { id: number; other_project_id: number; title: string; version: string };
type Mapping = {
  id: number;
  other_project_id: number;
  reason: string;
  can_confirm: boolean;
  confirmation: object | null;
  left_standard: Standard;
  right_standard: Standard;
  pairs: Pair[];
};
type Reading = Clause & { conclusion: string | null };
type Report = Page<{ left: Reading; right: Reading; change: string }>;
const props = defineProps<{ base: string; project: Project; projects: Project[] }>();
const path = props.base + "/" + props.project.id + "/standard-mappings";
const loading = ref(false);
const failed = ref(false);
const creating = ref(false);
const mappings = ref<MappingRow[]>([]);
const moreMappings = ref(false);
const mappingId = ref<number>();
const mapping = ref<Mapping>();
const otherId = ref<number>();
const leftId = ref<number>();
const rightId = ref<number>();
const nodes = reactive({ left: [] as Clause[], right: [] as Clause[] });
const searching = reactive({ left: false, right: false });
const searches = { left: 0, right: 0 };
const draft = ref<Pair[]>([]);
const leftRound = ref<number>();
const rightRound = ref<number>();
const otherRounds = ref<Round[]>([]);
const report = ref<Report>();
const offset = ref(0);
const transitions: Record<string, string> = {
  unassessed: "未评估",
  not_applicable: "不适用",
  incomparable: "跨版本结果不可直接排序",
};
function label(row: Clause) {
  return row.code + " · " + row.title;
}
function roundLabel(row: Round) {
  return "第 " + row.number + " 轮 · " + row.cutoff;
}
function resetDraft() {
  ++searches.right;
  nodes.right = [];
  searching.right = false;
  rightId.value = undefined;
  draft.value = [];
}
async function search(side: "left" | "right", keyword: string) {
  const id = side === "left" ? props.project.id : otherId.value;
  if (!id) return;
  const request = ++searches[side];
  searching[side] = true;
  try {
    const result = await api<Page<Clause>>(`${props.base}/${id}/round-scope`, {
      params: { keyword },
    });
    if (request === searches[side]) nodes[side] = result.items;
  } catch {
    if (request === searches[side]) nodes[side] = [];
  } finally {
    if (request === searches[side]) searching[side] = false;
  }
}
function addPair() {
  const left = nodes.left.find((row) => row.id === leftId.value);
  const right = nodes.right.find((row) => row.id === rightId.value);
  if (!left || !right) return;
  if (draft.value.some((row) => row.left.id === left.id || row.right.id === right.id)) {
    ElMessage.warning("每个条款只可匹配一次");
    return;
  }
  draft.value.push({ left, right });
  leftId.value = undefined;
  rightId.value = undefined;
}
let nextMappingsOffset = 0;
async function listMappings(append = false) {
  const start = append ? nextMappingsOffset : 0;
  try {
    const result = await api<Page<MappingRow>>(path, { params: { offset: start } });
    mappings.value = append ? [...mappings.value, ...result.items] : result.items;
    moreMappings.value = result.has_more;
    nextMappingsOffset = start + 50;
  } catch {
    failed.value = true;
  }
}
async function openMapping(id: number) {
  loading.value = true;
  failed.value = false;
  report.value = undefined;
  leftRound.value = undefined;
  rightRound.value = undefined;
  try {
    const result = await api<Mapping>(path + "/" + id);
    const other = await api<Project>(props.base + "/" + result.other_project_id);
    otherRounds.value = (other.rounds || []).filter((row) => row.status === "reviewed");
    mapping.value = result;
  } catch {
    mapping.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function propose() {
  if (loading.value || !draft.value.length) return;
  const reason = await actionReason("提交映射依据");
  if (!reason || loading.value) return;
  loading.value = true;
  try {
    const result = await api<{ id: number }>(path, {
      method: "post",
      data: {
        other_project_id: otherId.value,
        reason,
        pairs: draft.value.map(({ left, right }) => ({ left: left.id, right: right.id })),
      },
    });
    creating.value = false;
    resetDraft();
    mappingId.value = result.id;
    await listMappings();
    await openMapping(result.id);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function confirm() {
  if (!mapping.value || loading.value) return;
  const id = mapping.value.id;
  const reason = await actionReason("确认映射依据");
  if (!reason || loading.value) return;
  loading.value = true;
  try {
    await api(path + "/" + id + "/confirm", { method: "post", data: { reason } });
    await openMapping(id);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function loadReport(start: number) {
  if (!mapping.value || !leftRound.value || !rightRound.value || loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    report.value = await api<Report>(path + "/" + mapping.value.id + "/report", {
      params: { left_round_id: leftRound.value, right_round_id: rightRound.value, offset: start },
    });
    offset.value = start;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(() => void listMappings());
</script>

<style scoped>
.mapping {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
.mapping p {
  margin: 0;
}
.mapping ul {
  padding-left: 1.25rem;
}
.mapping li {
  margin-bottom: 0.5rem;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
}
.controls :deep(.el-select) {
  width: min(100%, 19rem);
}
.controls :deep(.el-button) {
  margin: 0;
}
</style>
