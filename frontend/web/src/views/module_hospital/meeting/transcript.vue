<template>
  <section class="transcript">
    <h3>{{ title }}</h3>
    <p v-if="failed" role="alert">
      录音详情暂不可用。<ElButton link @click="loadHistory(0)">重试</ElButton>
    </p>
    <template v-if="history && !failed">
      <div class="actions">
        <ElButton v-if="!audioUrl" :loading="audioLoading" @click="loadAudio"
          >加载原始音频</ElButton
        >
        <audio
          v-else
          ref="audio"
          :src="audioUrl"
          controls
          preload="metadata"
          @loadedmetadata="applySeek"
        />
        <ElButton :loading="historyLoading" @click="loadHistory(0)">刷新任务</ElButton>
      </div>
      <p v-if="!available && !readOnly">转写服务尚未配置，仍可回放录音和查看已有版本。</p>
      <ElForm
        v-else-if="!active && !readOnly"
        label-position="top"
        :disabled="queuing"
        @submit.prevent="queue"
      >
        <div class="inputs">
          <ElFormItem label="转写语种">
            <ElSelect v-model="language">
              <ElOption label="中文" value="zh" /><ElOption label="英语" value="en" /><ElOption
                label="自动"
                value="auto"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="术语与热词（每行一项，最多 40 项）">
            <ElInput v-model="words" type="textarea" :rows="2" maxlength="1640" />
          </ElFormItem>
        </div>
        <ElButton type="primary" native-type="submit" :loading="queuing">{{
          history.jobs.length ? "重新转写" : "提交转写"
        }}</ElButton>
      </ElForm>
      <p v-if="active" role="status">
        转写任务{{ jobStates[active.status] }}，可关闭此窗口后再回来查看。
      </p>
      <details v-if="history.jobs.length" open>
        <summary>转写任务（{{ history.jobs.length }}）</summary>
        <ul>
          <li v-for="job in history.jobs" :key="job.id">
            #{{ job.id }} · {{ jobStates[job.status] }} · {{ job.model }} · {{ job.model_version }}
            <span v-if="job.error_code"> · {{ errors[job.error_code] || "处理失败" }}</span>
          </li>
        </ul>
      </details>
      <div v-if="history.versions.length" class="actions">
        <ElSelect
          v-model="versionId"
          aria-label="转写版本"
          :disabled="!!draft || saving"
          @change="loadVersion(0)"
        >
          <ElOption
            v-for="version in history.versions"
            :key="version.id"
            :value="version.id"
            :label="'第 ' + version.number + ' 版 · ' + (version.parent_id ? '校对' : '机器转写')"
          />
        </ElSelect>
        <ElButton
          v-if="history.has_more"
          :disabled="historyLoading || !!draft"
          @click="loadHistory(historyOffset + 50, true)"
          >加载更早版本</ElButton
        >
      </div>
      <section v-if="version" v-loading="versionLoading || saving" class="segments">
        <p>
          第 {{ version.number }} 版 · {{ version.segment_count }} 段
          <span v-if="version.reason"> · {{ version.reason }}</span>
        </p>
        <p>{{ version.job.model }} · {{ version.job.model_version }}</p>
        <p v-if="version.hotwords.length">术语 {{ version.hotwords.join("、") }}</p>
        <p v-if="version.segments.some((row) => row.speaker)">
          发言人标签用于区分段落，身份以会议记录为准。
        </p>
        <article v-for="segment in version.segments" :key="segment.index">
          <div class="actions">
            <ElButton
              link
              type="primary"
              :aria-label="'跳转原音 ' + timeLabel(segment.start_ms)"
              @click="seek(segment.start_ms)"
            >
              {{ timeLabel(segment.start_ms) }} — {{ timeLabel(segment.end_ms) }}
            </ElButton>
            <span v-if="segment.speaker">{{ segment.speaker }}</span>
            <ElButton
              v-if="!readOnly && version.id === latestId && !draft"
              link
              @click="edit(segment)"
              >校对此段</ElButton
            >
          </div>
          <p v-if="draft?.index !== segment.index" class="words">{{ segment.text }}</p>
          <ElForm v-else label-position="top" @submit.prevent="save">
            <ElFormItem label="校对正文"
              ><ElInput v-model="draft.text" type="textarea" maxlength="4000" :rows="3"
            /></ElFormItem>
            <ElFormItem label="发言人标签"
              ><ElInput v-model="draft.speaker" maxlength="64"
            /></ElFormItem>
            <div class="actions">
              <ElButton
                native-type="submit"
                type="primary"
                :loading="saving"
                :disabled="!draft.text.trim()"
                >保存为新版本</ElButton
              >
              <ElButton :disabled="saving" @click="draft = undefined">取消校对</ElButton>
            </div>
          </ElForm>
        </article>
        <div v-if="segmentOffset || version.has_more" class="actions">
          <ElButton
            :disabled="!segmentOffset || !!draft || versionLoading"
            @click="loadVersion(segmentOffset - 50)"
            >上一页</ElButton
          >
          <ElButton
            :disabled="!version.has_more || !!draft || versionLoading"
            @click="loadVersion(segmentOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { request } from "@utils";
import { api, newKey } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import type { Segment, SpeechJob, Version } from "./speech-types";

type History = { jobs: SpeechJob[]; versions: Version[]; has_more: boolean };
type Transcript = Version & {
  job: SpeechJob;
  hotwords: string[];
  segments: Segment[];
  has_more: boolean;
};
const props = defineProps<{
  path: string;
  title: string;
  available: boolean;
  readOnly?: boolean;
  initialVersionId?: number;
  initialTime?: number;
  initialIndex?: number;
}>();
const history = ref<History>();
const historyOffset = ref(0);
const historyLoading = ref(false);
const failed = ref(false);
const language = ref("zh");
const words = ref("");
const queuing = ref(false);
const active = computed(() =>
  history.value?.jobs.find((job) => job.status === "queued" || job.status === "running")
);
const versionId = ref<number>();
const latestId = ref<number>();
const version = ref<Transcript>();
const versionLoading = ref(false);
const segmentOffset = ref(0);
const draft = ref<{ index: number; text: string; speaker: string }>();
const saving = ref(false);
const audio = ref<HTMLAudioElement>();
const audioUrl = ref("");
const audioLoading = ref(false);
let seekTo: number | undefined;
let historySequence = 0;
let versionSequence = 0;
let audioSequence = 0;
let disposed = false;
let timer: number | undefined;
let jobKey = newKey();
let jobBody = "";
let editKey = newKey();
let editBody = "";
let correctionReason = "";
const jobStates = {
  queued: "排队中",
  running: "进行中",
  ready: "已完成",
  failed: "失败",
  expired: "已到期",
};
const errors: Record<string, string> = {
  provider_unavailable: "转写服务暂不可用",
  provider_timeout: "转写超时，可重新提交",
  no_speech: "未识别到带时间的语音",
  invalid_timestamps: "服务返回的时间定位无效",
  invalid_response: "服务返回的分段格式无效",
  access_changed: "任务发起人的权限已变更",
  worker_interrupted: "任务多次中断，可重新提交",
  recording_unavailable: "原始录音已到期或不可读",
  configuration_changed: "转写配置已变更，可重新提交",
  result_too_large: "转写内容超出允许大小",
};
function timeLabel(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  return (
    parts.map((part) => String(part).padStart(2, "0")).join(":") +
    "." +
    String(ms % 1000).padStart(3, "0")
  );
}
function clearAudio() {
  ++audioSequence;
  audio.value?.pause();
  if (audioUrl.value) URL.revokeObjectURL(audioUrl.value);
  audioUrl.value = "";
  audioLoading.value = false;
  seekTo = undefined;
}
async function loadAudio() {
  if (audioLoading.value || audioUrl.value || disposed) return;
  const sequence = ++audioSequence;
  audioLoading.value = true;
  try {
    const response = await request<Blob>({
      url: "/hospital" + props.path + "/audio",
      responseType: "blob",
      timeout: 120_000,
    });
    if (sequence !== audioSequence || disposed) return;
    audioUrl.value = URL.createObjectURL(response.data);
  } catch {
    seekTo = undefined;
  } finally {
    if (sequence === audioSequence) audioLoading.value = false;
  }
}
function applySeek() {
  if (seekTo === undefined || !audio.value || audio.value.readyState < 1) return;
  const duration = audio.value.duration;
  audio.value.currentTime = Number.isFinite(duration) ? Math.min(seekTo, duration) : seekTo;
  seekTo = undefined;
}
async function seek(ms: number) {
  seekTo = ms / 1000;
  if (!audioUrl.value) await loadAudio();
  await nextTick();
  applySeek();
}
async function loadHistory(offset: number, append = false) {
  const sequence = ++historySequence;
  historyLoading.value = true;
  try {
    const result = await api<History>(props.path + "/history", { params: { offset } });
    if (disposed || sequence !== historySequence) return;
    failed.value = false;
    if (append && history.value) {
      result.jobs = [
        ...new Map([...history.value.jobs, ...result.jobs].map((row) => [row.id, row])).values(),
      ];
      result.versions = [
        ...new Map(
          [...history.value.versions, ...result.versions].map((row) => [row.id, row])
        ).values(),
      ];
    } else {
      latestId.value = result.versions[0]?.id;
    }
    historyOffset.value = offset;
    history.value = result;
    if (!versionId.value && latestId.value) {
      versionId.value = latestId.value;
      await loadVersion(0);
    }
  } catch {
    if (sequence !== historySequence || disposed) return;
    failed.value = true;
    clearAudio();
  } finally {
    if (sequence === historySequence) historyLoading.value = false;
  }
}
async function loadVersion(offset: number) {
  const id = versionId.value;
  if (!id) return;
  const sequence = ++versionSequence;
  versionLoading.value = true;
  try {
    const result = await api<Transcript>(props.path + "/versions/" + id, { params: { offset } });
    if (sequence !== versionSequence || disposed) return;
    version.value = result;
    segmentOffset.value = offset;
  } catch {
    if (sequence === versionSequence) version.value = undefined;
  } finally {
    if (sequence === versionSequence) versionLoading.value = false;
  }
}
async function queue() {
  if (active.value || queuing.value) return;
  const hotwords = [
    ...new Set(
      words.value
        .split(/[\n,，、]+/)
        .map((word) => word.trim())
        .filter(Boolean)
    ),
  ];
  if (hotwords.length > 40 || hotwords.some((word) => word.length > 40)) {
    ElMessage.warning("术语最多 40 项，每项最多 40 字");
    return;
  }
  const data = { language: language.value, hotwords };
  const fingerprint = JSON.stringify(data);
  if (jobBody && jobBody !== fingerprint) jobKey = newKey();
  jobBody = fingerprint;
  queuing.value = true;
  try {
    await api(props.path + "/jobs", {
      method: "post",
      data,
      headers: { "Idempotency-Key": jobKey },
    });
    jobKey = newKey();
    jobBody = "";
  } catch {
    // Retain the same request key if the response was lost.
  } finally {
    await loadHistory(0);
    queuing.value = false;
  }
}
function edit(segment: Segment) {
  draft.value = { index: segment.index, speaker: segment.speaker ?? "", text: segment.text };
  editKey = newKey();
  editBody = "";
  correctionReason = "";
}
async function save() {
  if (!draft.value || !version.value || saving.value) return;
  if (version.value.id !== latestId.value) {
    ElMessage.warning("已有更新版本，请取消当前校对后打开新版本");
    return;
  }
  const original = draft.value;
  const base = version.value.id;
  const reason = correctionReason || (await actionReason("保存校对版本", "填写校对说明", 250));
  if (!reason || saving.value || draft.value !== original) return;
  correctionReason = reason;
  const data = {
    base_id: base,
    reason,
    edits: [
      { index: original.index, text: original.text, speaker: original.speaker.trim() || null },
    ],
  };
  const fingerprint = JSON.stringify(data);
  if (editBody && editBody !== fingerprint) editKey = newKey();
  editBody = fingerprint;
  saving.value = true;
  try {
    const saved = await api<Version>(props.path + "/versions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": editKey },
    });
    draft.value = undefined;
    versionId.value = saved.id;
    await loadVersion(segmentOffset.value);
  } catch {
    // Keep the current edits available if the request needs to be retried.
  } finally {
    await loadHistory(0);
    saving.value = false;
  }
}
onMounted(async () => {
  versionId.value = props.initialVersionId;
  await loadHistory(0);
  if (props.initialVersionId) await loadVersion(Math.floor((props.initialIndex ?? 0) / 50) * 50);
  if (props.initialTime !== undefined) await seek(props.initialTime);
  if (disposed) return;
  timer = window.setInterval(() => {
    if (!historyLoading.value && active.value) void loadHistory(0);
  }, 3500);
});
onBeforeUnmount(() => {
  disposed = true;
  if (timer !== undefined) window.clearInterval(timer);
  clearAudio();
});
</script>

<style scoped>
.transcript,
.segments {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
.inputs {
  display: grid;
  gap: 0.5rem;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
}
.actions {
  display: flex;
  gap: 0.5rem;
  align-items: center;
  flex-wrap: wrap;
}
.actions :deep(.el-button) {
  margin: 0;
}
.actions :deep(.el-select) {
  width: min(100%, 22rem);
}
audio {
  max-width: 100%;
}
.transcript h3,
.transcript p,
.transcript ul {
  margin: 0;
}
.transcript ul {
  padding-left: 1.25rem;
}
.segments article {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.25rem 0 0.65rem;
}
.words {
  white-space: pre-wrap;
}
</style>
