<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <ElFormItem label="新建方式">
      <ElSelect v-model="mode" @change="resetSource">
        <ElOption label="空白新建" value="blank" />
        <ElOption label="参考历史" value="history" :disabled="!reviewed.length" />
        <ElOption label="重点条目局部复评" value="partial" :disabled="!reviewed.length" />
        <ElOption label="独立修订" value="revision" :disabled="!reviewed.length" />
      </ElSelect>
    </ElFormItem>
    <ElFormItem v-if="mode !== 'blank'" label="参考的已定稿轮次">
      <ElSelect v-model="sourceId" @change="changeSource">
        <ElOption
          v-for="row in reviewed"
          :key="row.id"
          :value="row.id"
          :label="'第 ' + row.number + ' 轮 · ' + row.cutoff"
        />
      </ElSelect>
    </ElFormItem>
    <ElFormItem v-if="mode === 'partial' && sourceId" label="复评范围">
      <div class="scope">
        <div class="controls">
          <ElInput
            v-model="keyword"
            placeholder="条款编号或名称"
            maxlength="100"
            @keydown.enter.prevent="find(0)"
          />
          <ElButton @click="find(0)">搜索条目</ElButton>
          <span>已选 {{ selected.size }} 条</span>
        </div>
        <p v-if="findFailed" role="alert">范围加载失败，请重试搜索。</p>
        <div v-loading="searching">
          <div v-for="row in nodes" :key="row.id">
            <ElCheckbox :model-value="selected.has(row.id)" @change="toggle(row.id)">
              {{ row.code }} {{ row.title }}
            </ElCheckbox>
          </div>
          <ElButton :disabled="!offset || searching" @click="find(offset - 50)">上一页</ElButton>
          <ElButton :disabled="!more || searching" @click="find(offset + 50)">下一页</ElButton>
        </div>
      </div>
    </ElFormItem>
    <ElFormItem label="轮次截止日期">
      <ElDatePicker
        v-model="cutoff"
        type="date"
        value-format="YYYY-MM-DD"
        :disabled="mode === 'revision'"
      />
    </ElFormItem>
    <ElFormItem label="建轮依据">
      <ElInput v-model="reason" maxlength="500" type="textarea" />
    </ElFormItem>
    <p v-if="mode !== 'blank'">
      沿用材料要求和仍具办理权限的人员分工。请重新确认档案证据并填报本轮指标。
    </p>
    <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!ready"
      >创建轮次</ElButton
    >
  </ElForm>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api, newKey } from "../archive/intake";
import type { Node, Page, Round, RoundMode } from "./types";

const props = defineProps<{ path: string; rounds: Round[] }>();
const emit = defineEmits<{ created: [number] }>();
const reviewed = computed(() => props.rounds.filter((row) => row.status === "reviewed"));
const mode = ref<RoundMode>("blank");
const sourceId = ref<number>();
const cutoff = ref("");
const reason = ref("");
const saving = ref(false);
const keyword = ref("");
const nodes = ref<Node[]>([]);
const offset = ref(0);
const more = ref(false);
const searching = ref(false);
const findFailed = ref(false);
const selected = reactive(new Set<number>());
const ready = computed(
  () =>
    cutoff.value &&
    reason.value.trim() &&
    (mode.value === "blank" || sourceId.value) &&
    (mode.value !== "partial" || selected.size > 0)
);
let searchId = 0;
let previous = "";
let key = newKey();

function resetSource() {
  sourceId.value = undefined;
  changeSource();
}
function changeSource() {
  ++searchId;
  searching.value = false;
  nodes.value = [];
  selected.clear();
  findFailed.value = false;
  cutoff.value = reviewed.value.find((row) => row.id === sourceId.value)?.cutoff || "";
  if (mode.value === "partial" && sourceId.value) void find(0);
}
function toggle(id: number) {
  if (selected.has(id)) selected.delete(id);
  else if (selected.size < 1500) selected.add(id);
}
async function find(start: number) {
  const requestId = ++searchId;
  searching.value = true;
  findFailed.value = false;
  try {
    const result = await api<Page<Node>>(props.path + "/round-scope", {
      params: { keyword: keyword.value.trim(), offset: start },
    });
    if (requestId !== searchId) return;
    nodes.value = result.items;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    if (requestId === searchId) findFailed.value = true;
  } finally {
    if (requestId === searchId) searching.value = false;
  }
}
async function save() {
  if (saving.value || !ready.value) return;
  const data = {
    mode: mode.value,
    cutoff: cutoff.value,
    reason: reason.value.trim(),
    source_round_id: sourceId.value,
    node_ids: [...selected].sort((a, b) => a - b),
  };
  const fingerprint = JSON.stringify(data);
  if (previous && previous !== fingerprint) key = newKey();
  previous = fingerprint;
  saving.value = true;
  try {
    const row = await api<Round>(props.path + "/rounds", {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    emit("created", row.id);
  } catch {
    // Preserve the form and idempotency key for retry.
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.scope {
  width: 100%;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.controls :deep(.el-input) {
  width: min(100%, 18rem);
}
.scope :deep(.el-checkbox) {
  height: auto;
  min-height: 2rem;
  white-space: normal;
}
</style>
