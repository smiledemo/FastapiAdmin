<template>
  <section v-loading="loading" class="minutes">
    <p v-if="failed" role="alert">纪要加载失败。<ElButton link @click="refresh">重试</ElButton></p>
    <template v-if="state">
      <div class="actions">
        <ElButton v-if="state.can_edit && !editing" @click="edit">编写新版本</ElButton>
        <ElButton @click="refresh">刷新纪要及档案状态</ElButton>
      </div>
      <p v-if="!state.items.length && !editing">暂无可查看的纪要。</p>
      <div v-if="state.items.length" class="actions">
        <ElSelect
          v-model="selectedId"
          aria-label="纪要版本"
          placeholder="选择纪要版本"
          :disabled="editing || working"
          @change="select"
        >
          <ElOption
            v-for="row in state.items"
            :key="row.id"
            :value="row.id"
            :label="'第 ' + row.number + ' 版 · ' + (row.confirmed_at ? '已确认' : '草稿')"
          />
        </ElSelect>
        <ElButton v-if="state.has_more" :disabled="editing || working" @click="loadMore"
          >更早版本</ElButton
        >
      </div>
      <template v-if="entry && !editing">
        <h3 v-if="entry.body">{{ entry.body.title }}</h3>
        <p v-if="entry.body" class="body">{{ entry.body.summary }}</p>
        <template v-if="entry.body?.decisions.length">
          <h4>会议决定</h4>
          <ol>
            <li v-for="(item, index) in entry.body.decisions" :key="index">{{ item }}</li>
          </ol>
        </template>
        <p v-if="state.can_edit && !entry.body">该草稿的转写来源已不可访问。</p>
        <p v-if="entry.confirmed_at">
          人工确认于 {{ new Date(entry.confirmed_at).toLocaleString() }}
        </p>
        <p v-if="entry.confirmation_note">{{ entry.confirmation_note }}</p>
        <p v-if="entry.suggestion">
          摘要建议 {{ entry.suggestion.model }} · {{ entry.suggestion.prompt_version }}
        </p>
        <details v-if="entry.source">
          <summary>转写来源 · {{ entry.source.segments.length }} 段</summary>
          <div class="actions">
            <ElButton
              v-for="segment in entry.source.segments"
              :key="segment.index"
              link
              type="primary"
              @click="openSource(entry.source, segment)"
              >第 {{ segment.index + 1 }} 段 ·
              {{ (segment.start_ms / 1000).toFixed(1) }} 秒</ElButton
            >
          </div>
        </details>
        <div class="actions">
          <ElButton
            v-if="entry.body && !entry.confirmed_at && entry.id === latestId && state.can_confirm"
            type="primary"
            :disabled="working"
            @click="confirm"
            >人工确认</ElButton
          >
          <ElButton
            v-if="entry.can_prepare_archive && state.can_edit"
            :disabled="working"
            @click="archiveOpen = true"
            >建立纪要档案</ElButton
          >
          <template v-if="entry.archive">
            <ElTag>{{ archiveLabels[entry.archive.status] || entry.archive.status }}</ElTag>
            <ElButton v-if="entry.can_complete_archive" :loading="working" @click="completeArchive"
              >继续生成原件</ElButton
            >
            <ElButton
              v-else-if="entry.archive.status !== 'conflict'"
              link
              type="primary"
              @click="emit('archive', entry.archive.id)"
            >
              打开档案办理
            </ElButton>
          </template>
        </div>
      </template>
      <ElForm v-if="editing" label-position="top" :disabled="working" @submit.prevent="save">
        <details v-if="state.can_select_source" class="input-source">
          <summary>转写来源与 AI 摘要建议</summary>
          <div class="fields">
            <ElFormItem label="来源录音">
              <ElSelect v-model="recordingId" clearable @change="changeRecording">
                <ElOption
                  v-for="row in recordings"
                  :key="row.id"
                  :value="row.id"
                  :label="row.title"
                />
              </ElSelect>
            </ElFormItem>
            <ElFormItem v-if="recordingId" label="转写版本">
              <ElSelect v-model="transcriptId" clearable @change="resetSuggestion">
                <ElOption
                  v-for="row in transcripts"
                  :key="row.id"
                  :value="row.id"
                  :label="'第 ' + row.number + ' 版'"
                />
              </ElSelect>
            </ElFormItem>
            <ElFormItem v-if="transcriptId" label="起始段号">
              <ElInputNumber
                v-model="start"
                :min="1"
                :max="3000"
                :precision="0"
                @change="resetSuggestion"
              />
            </ElFormItem>
            <ElFormItem v-if="transcriptId" label="连续段数">
              <ElInputNumber
                v-model="count"
                :min="1"
                :max="40"
                :precision="0"
                @change="resetSuggestion"
              />
            </ElFormItem>
          </div>
          <p v-if="!state.can_suggest">当前会议可直接编写人工纪要。</p>
          <ElButton v-else :disabled="!scope" :loading="working" @click="suggest"
            >生成摘要建议</ElButton
          >
          <template v-if="suggestion">
            <h4>AI 建议 · {{ suggestion.model }}</h4>
            <p class="body">{{ suggestion.body.summary }}</p>
            <ul v-if="suggestion.body.decisions.length">
              <li v-for="(item, index) in suggestion.body.decisions" :key="index">{{ item }}</li>
            </ul>
            <ElButton @click="adopt">{{ adoptedId ? "重新填入草稿" : "填入草稿供校对" }}</ElButton>
          </template>
        </details>
        <ElFormItem label="纪要标题"><ElInput v-model="title" maxlength="150" /></ElFormItem>
        <ElFormItem label="会议摘要"
          ><ElInput v-model="summary" type="textarea" :rows="5" maxlength="6000"
        /></ElFormItem>
        <ElFormItem label="会议决定（每行一项）"
          ><ElInput v-model="decisions" type="textarea" :rows="4"
        /></ElFormItem>
        <div class="actions">
          <ElButton
            native-type="submit"
            type="primary"
            :loading="working"
            :disabled="!title.trim() || !summary.trim() || (!!transcriptId && !scope)"
          >
            保存纪要草稿
          </ElButton>
          <ElButton :disabled="working" @click="editing = false">取消</ElButton>
        </div>
      </ElForm>
    </template>
  </section>

  <ElDialog
    v-model="archiveOpen"
    title="建立纪要档案"
    append-to-body
    width="min(94vw, 620px)"
    destroy-on-close
    @open="loadCatalog"
  >
    <ElForm label-position="top" :disabled="working" @submit.prevent="prepareArchive">
      <ElFormItem label="档案目录">
        <ElSelect v-model="directoryId" filterable>
          <ElOption v-for="row in directories" :key="row.id" :value="row.id" :label="row.name" />
        </ElSelect>
        <ElButton v-if="directoryMore" link @click="moreCatalog('directories')">更多目录</ElButton>
      </ElFormItem>
      <ElFormItem label="档案分类">
        <ElSelect v-model="categoryId" filterable>
          <ElOption v-for="row in categories" :key="row.id" :value="row.id" :label="row.name" />
        </ElSelect>
        <ElButton v-if="categoryMore" link @click="moreCatalog('categories')">更多分类</ElButton>
      </ElFormItem>
      <ElButton
        type="primary"
        native-type="submit"
        :loading="working"
        :disabled="!directoryId || !categoryId"
        >生成档案原件</ElButton
      >
    </ElForm>
  </ElDialog>
  <ElDialog
    :model-value="!!sourceTarget"
    title="纪要转写来源"
    append-to-body
    width="min(94vw, 850px)"
    destroy-on-close
    @close="sourceTarget = undefined"
  >
    <MeetingTranscript
      v-if="sourceTarget"
      :path="recordingPath + '/' + sourceTarget.recording_id"
      title="纪要转写来源"
      :available="false"
      :initial-version-id="sourceTarget.transcript_id"
      :initial-time="sourceTarget.start_ms"
      :initial-index="sourceTarget.index"
      read-only
    />
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, newKey } from "../archive/intake";
import { workflowLabels } from "../archive/workflow";
import { actionReason } from "../assessment/review-ui";
import MeetingTranscript from "./transcript.vue";
import type { Recording, Version } from "./speech-types";

type Body = { title: string; summary: string; decisions: string[] };
type Source = {
  recording_id: number;
  transcript_id: number;
  segments: { index: number; start_ms: number; end_ms: number }[];
};
type Suggestion = { id: number; model: string; prompt_version: string; body: Body; source: Source };
type Entry = {
  id: number;
  number: number;
  confirmed_at: string | null;
  confirmation_note?: string;
  archive: { id: number; status: string; title: string } | null;
  body?: Body;
  source?: Source;
  suggestion?: Suggestion;
  can_prepare_archive?: boolean;
  can_complete_archive?: boolean;
};
type Info = {
  items: Entry[];
  has_more: boolean;
  can_edit: boolean;
  can_confirm: boolean;
  can_select_source: boolean;
  can_suggest: boolean;
};
type Catalog = { id: number; name: string };
const props = defineProps<{ meetingId: number; meetingTitle: string }>();
const emit = defineEmits<{ archive: [number] }>();
const base = "/meetings/" + props.meetingId;
const path = base + "/minutes";
const recordingPath = base + "/recordings";
const archiveLabels: Record<string, string> = {
  ...workflowLabels,
  preparing: "待生成原件",
  conflict: "原件与确认纪要不符",
};
const state = ref<Info>();
const entry = ref<Entry>();
const selectedId = ref<number>();
const latestId = ref<number>();
const offset = ref(0);
const failed = ref(false);
const loading = ref(false);
const working = ref(false);
const editing = ref(false);
const recordings = ref<Recording[]>([]);
const transcripts = ref<Version[]>([]);
const recordingId = ref<number>();
const transcriptId = ref<number>();
const start = ref(1);
const count = ref(20);
const title = ref("");
const summary = ref("");
const decisions = ref("");
const suggestion = ref<Suggestion>();
const adoptedId = ref<number>();
const archiveOpen = ref(false);
const directories = ref<Catalog[]>([]);
const categories = ref<Catalog[]>([]);
const directoryMore = ref(false);
const categoryMore = ref(false);
const directoryId = ref<number>();
const categoryId = ref<number>();
const sourceTarget = ref<{
  recording_id: number;
  transcript_id: number;
  start_ms: number;
  index: number;
}>();
const scope = computed(() =>
  recordingId.value && transcriptId.value && start.value && count.value
    ? {
        recording_id: recordingId.value,
        transcript_id: transcriptId.value,
        start: start.value - 1,
        count: count.value,
      }
    : undefined
);
let saveKey = newKey();
let saveBody = "";
let suggestionKey = newKey();
let suggestionBody = "";
let selectionRequest = 0;
let recordingRequest = 0;

async function select(id: number) {
  const sequence = ++selectionRequest;
  const listEntry = state.value?.items.find((row) => row.id === id);
  entry.value = listEntry;
  if (!state.value?.can_edit) return;
  try {
    const result = await api<Entry>(path + "/versions/" + id);
    if (sequence === selectionRequest) entry.value = result;
  } catch {
    if (sequence === selectionRequest) failed.value = true;
  }
}
async function refresh() {
  if (loading.value || editing.value) return;
  loading.value = true;
  failed.value = false;
  try {
    state.value = await api<Info>(path);
    offset.value = 0;
    latestId.value = state.value.items[0]?.id;
    if (!state.value.items.some((row) => row.id === selectedId.value))
      selectedId.value = latestId.value;
    if (selectedId.value) await select(selectedId.value);
    else entry.value = undefined;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function loadMore() {
  if (!state.value || loading.value) return;
  loading.value = true;
  try {
    const next = offset.value + 50;
    const result = await api<Info>(path, { params: { offset: next } });
    state.value.items.push(...result.items);
    state.value.has_more = result.has_more;
    offset.value = next;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function edit() {
  if (working.value || loading.value) return;
  if (latestId.value && entry.value?.id !== latestId.value) {
    selectedId.value = latestId.value;
    await select(latestId.value);
  }
  title.value = entry.value?.body?.title ?? props.meetingTitle;
  summary.value = entry.value?.body?.summary ?? "";
  decisions.value = entry.value?.body?.decisions.join("\n") ?? "";
  recordingId.value = entry.value?.source?.recording_id;
  transcriptId.value = entry.value?.source?.transcript_id;
  start.value = (entry.value?.source?.segments[0]?.index ?? 0) + 1;
  count.value = entry.value?.source?.segments.length || 20;
  resetSuggestion();
  adoptedId.value = entry.value?.suggestion?.id;
  saveKey = newKey();
  saveBody = "";
  editing.value = true;
  if (!state.value?.can_select_source) return;
  try {
    const result = await api<{ items: Recording[] }>(recordingPath);
    recordings.value = result.items.filter((row) => row.status === "ready");
    if (recordingId.value) await loadTranscripts(recordingId.value);
  } catch {
    // Manual entry remains available.
  }
}
function resetSuggestion() {
  suggestion.value = undefined;
  adoptedId.value = undefined;
}
function changeRecording() {
  ++recordingRequest;
  transcriptId.value = undefined;
  transcripts.value = [];
  resetSuggestion();
  if (recordingId.value) void loadTranscripts(recordingId.value);
}
async function loadTranscripts(id: number) {
  const request = ++recordingRequest;
  try {
    const data = await api<{ versions: Version[] }>(recordingPath + "/" + id + "/history");
    if (request === recordingRequest) transcripts.value = data.versions;
  } catch {
    if (request === recordingRequest) transcripts.value = [];
  }
}
async function suggest() {
  if (!scope.value || working.value) return;
  const data = scope.value;
  const fingerprint = JSON.stringify(data);
  if (suggestionBody && suggestionBody !== fingerprint) suggestionKey = newKey();
  suggestionBody = fingerprint;
  working.value = true;
  try {
    suggestion.value = await api<Suggestion>(path + "/suggestions", {
      method: "post",
      data,
      timeout: 45000,
      headers: { "Idempotency-Key": suggestionKey },
    });
  } catch {
    // Leave the current manual draft available.
  } finally {
    working.value = false;
  }
}
function adopt() {
  if (!suggestion.value) return;
  title.value = suggestion.value.body.title;
  summary.value = suggestion.value.body.summary;
  decisions.value = suggestion.value.body.decisions.join("\n");
  adoptedId.value = suggestion.value.id;
}
async function save() {
  if (working.value || !title.value.trim() || !summary.value.trim()) return;
  const items = decisions.value
    .split("\n")
    .map((text) => text.trim())
    .filter(Boolean);
  if (items.length > 25 || items.some((item) => item.length > 500)) {
    ElMessage.warning("会议决定最多 25 项，每项最多 500 字");
    return;
  }
  const data = {
    base_id: latestId.value || null,
    title: title.value.trim(),
    summary: summary.value.trim(),
    decisions: items,
    source: adoptedId.value ? undefined : scope.value,
    suggestion_id: adoptedId.value,
  };
  const fingerprint = JSON.stringify(data);
  if (saveBody && saveBody !== fingerprint) saveKey = newKey();
  saveBody = fingerprint;
  working.value = true;
  try {
    const saved = await api<Entry>(path + "/versions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": saveKey },
    });
    editing.value = false;
    selectedId.value = saved.id;
    await refresh();
  } catch {
    // Keep the draft and key for retry.
  } finally {
    working.value = false;
  }
}
async function confirm() {
  const id = entry.value?.id;
  if (!id || working.value) return;
  const reason = await actionReason("人工确认纪要", "填写核对依据", 250);
  if (!reason || working.value) return;
  working.value = true;
  try {
    entry.value = await api<Entry>(path + "/versions/" + id + "/confirm", {
      method: "post",
      data: { reason },
    });
    await refresh();
  } catch {
    // The shared client reports changes to the source or latest version.
  } finally {
    working.value = false;
  }
}
async function moreCatalog(kind: "directories" | "categories", first = false) {
  const list = kind === "directories" ? directories : categories;
  const more = kind === "directories" ? directoryMore : categoryMore;
  try {
    const rows = await api<Catalog[]>("/archives/" + kind, {
      params: { offset: first ? 0 : list.value.length },
    });
    list.value = first ? rows : [...list.value, ...rows];
    more.value = rows.length === 50;
  } catch {
    more.value = false;
  }
}
function loadCatalog() {
  void Promise.all([moreCatalog("directories", true), moreCatalog("categories", true)]);
}
async function prepareArchive() {
  const id = entry.value?.id;
  if (!id || working.value || !directoryId.value || !categoryId.value) return;
  working.value = true;
  try {
    entry.value = await api<Entry>(path + "/versions/" + id + "/archive", {
      method: "post",
      data: { directory_id: directoryId.value, category_id: categoryId.value },
    });
    archiveOpen.value = false;
  } catch {
    return;
  } finally {
    working.value = false;
  }
  if (entry.value.can_complete_archive) await completeArchive();
  else await refresh();
}
async function completeArchive() {
  if (!entry.value || working.value) return;
  working.value = true;
  try {
    entry.value = await api<Entry>(path + "/versions/" + entry.value.id + "/archive-content", {
      method: "post",
      timeout: 120000,
    });
  } catch {
    // The prepared archive remains available for retry.
  } finally {
    await refresh();
    working.value = false;
  }
}
function openSource(source: Source | undefined, segment: { start_ms: number; index: number }) {
  if (source)
    sourceTarget.value = {
      recording_id: source.recording_id,
      transcript_id: source.transcript_id,
      ...segment,
    };
}
onMounted(() => void refresh());
</script>

<style scoped>
.minutes {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
.minutes p,
.minutes h3,
.minutes h4 {
  margin: 0;
}
.minutes ol,
.minutes ul {
  margin: 0;
  padding-left: 1.25rem;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
.actions :deep(.el-select) {
  width: min(100%, 18rem);
}
.body {
  white-space: pre-wrap;
}
.fields {
  display: grid;
  gap: 0 0.8rem;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
  margin-top: 0.6rem;
}
.input-source {
  margin: 0 0 0.75rem;
}
.input-source p,
.input-source h4 {
  margin: 0.65rem 0;
}
</style>
