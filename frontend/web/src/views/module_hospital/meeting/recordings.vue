<template>
  <section class="recordings" v-loading="loading">
    <p v-if="failed" role="alert">
      录音列表加载失败。<ElButton link @click="load(offset)">重试</ElButton>
    </p>
    <template v-if="info">
      <div class="actions">
        <ElButton v-if="info.can_add" type="primary" @click="add()">上传或录制</ElButton>
        <ElButton @click="load(offset)">刷新</ElButton>
      </div>
      <p v-if="!info.items.length">暂无会议录音。</p>
      <ul v-else>
        <li v-for="row in info.items" :key="row.id">
          <div class="actions">
            <strong>{{ row.title }}</strong>
            <ElTag>{{ statusLabels[row.status] }}</ElTag>
            <ElButton v-if="row.status === 'ready'" link type="primary" @click="current = row"
              >回放与转写</ElButton
            >
            <ElButton v-if="row.can_upload" link @click="add(row)">继续上传</ElButton>
          </div>
          <p v-if="row.status !== 'expired'">
            {{ new Date(row.expires_at).toLocaleString() }}
            {{ row.status === "ready" ? "留存到期" : "上传到期" }}
            <span v-if="row.record_id"> · 现场记录 #{{ row.record_id }}</span>
          </p>
        </li>
      </ul>
      <div v-if="offset || info.has_more" class="actions">
        <ElButton :disabled="!offset" @click="load(offset - 50)">上一页</ElButton>
        <ElButton :disabled="!info.has_more" @click="load(offset + 50)">下一页</ElButton>
      </div>
    </template>
  </section>
  <ElDialog
    v-model="uploadOpen"
    :title="pending ? '继续上传录音' : '上传或录制'"
    append-to-body
    width="min(94vw, 650px)"
    destroy-on-close
    :before-close="beforeClose"
    @closed="reset"
  >
    <ElForm v-if="info" label-position="top" @submit.prevent="upload">
      <div class="actions">
        <ElButton :disabled="working || capturing || askingMic" @click="fileInput?.click()"
          >选择音频文件</ElButton
        >
        <ElButton
          v-if="canRecord && !pending && !capturing"
          :disabled="working || askingMic"
          @click="start"
          >开始录音</ElButton
        >
        <ElButton v-if="capturing" type="danger" @click="stop">停止录音</ElButton>
        <span v-if="capturing" class="recording-status" role="status"
          >正在录音 · {{ elapsed }} 秒</span
        >
      </div>
      <input
        ref="fileInput"
        hidden
        type="file"
        accept=".wav,.mp3,.m4a,.webm,.ogg,.opus"
        @change="choose"
      />
      <p v-if="localFile">
        {{ localFile.name }} · {{ (localFile.size / 1024 / 1024).toFixed(2) }} MB
      </p>
      <p v-else-if="pending">请选择原录音文件继续上传。</p>
      <p v-if="uploadError" role="alert">{{ uploadError }}</p>
      <template v-if="!pending">
        <ElFormItem label="录音名称"
          ><ElInput v-model="title" maxlength="150" :disabled="working || !!reserved"
        /></ElFormItem>
        <ElFormItem label="留存天数">
          <ElInputNumber
            v-model="retention"
            :min="1"
            :max="info.retention_days"
            :precision="0"
            :disabled="working || !!reserved"
          />
        </ElFormItem>
        <ElFormItem v-if="records.length" label="关联现场记录">
          <ElSelect
            v-model="recordId"
            placeholder="选填"
            clearable
            :disabled="working || !!reserved"
          >
            <ElOption
              v-for="row in records"
              :key="row.id"
              :value="row.id"
              :label="'#' + row.id + ' · ' + row.content.slice(0, 40)"
            />
          </ElSelect>
        </ElFormItem>
      </template>
      <p>
        单份上限
        {{
          Math.round(info.max_audio_bytes / 1024 / 1024)
        }}
        MB。录音及转写正文将在留存期结束后清理。
      </p>
      <ElButton
        type="primary"
        native-type="submit"
        :loading="working"
        :disabled="
          capturing || askingMic || !localFile || (!pending && (!title.trim() || !retention))
        "
      >
        上传录音
      </ElButton>
    </ElForm>
  </ElDialog>
  <ElDialog
    :model-value="!!current"
    title="录音回放与转写"
    append-to-body
    width="min(94vw, 900px)"
    destroy-on-close
    @close="current = undefined"
  >
    <MeetingTranscript
      v-if="current && info"
      :path="path + '/' + current.id"
      :title="current.title"
      :available="info.speech_available"
    />
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from "vue";
import { api, newKey, sha256 } from "../archive/intake";
import MeetingTranscript from "./transcript.vue";
import { audioTypes, type Recording } from "./speech-types";
import type { FieldRecord } from "./types";

type Info = {
  items: Recording[];
  has_more: boolean;
  max_audio_bytes: number;
  retention_days: number;
  can_add: boolean;
  speech_available: boolean;
};
const props = defineProps<{ meetingId: number; records: FieldRecord[] }>();
const path = "/meetings/" + props.meetingId + "/recordings";
const statusLabels = { ready: "已上传", uploading: "待上传", expired: "留存已到期" };
const info = ref<Info>();
const offset = ref(0);
const loading = ref(false);
const failed = ref(false);
const current = ref<Recording>();
const uploadOpen = ref(false);
const pending = ref<Recording>();
const reserved = ref<Recording>();
const localFile = shallowRef<File>();
const title = ref("");
const recordId = ref<number>();
const retention = ref<number>();
const working = ref(false);
const askingMic = ref(false);
const capturing = ref(false);
const elapsed = ref(0);
const uploadError = ref("");
const fileInput = ref<HTMLInputElement>();
const canRecord = computed(
  () => typeof MediaRecorder !== "undefined" && !!navigator.mediaDevices?.getUserMedia
);
let recorder: MediaRecorder | undefined;
let stream: MediaStream | undefined;
let clock: number | undefined;
let generation = 0;
let requestKey = newKey();
let requestBody = "";
let disposed = false;

async function load(start: number) {
  if (loading.value) return;
  failed.value = false;
  loading.value = true;
  try {
    info.value = await api<Info>(path, { params: { offset: start } });
    offset.value = start;
  } catch {
    info.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
function add(row?: Recording) {
  pending.value = row;
  retention.value = info.value?.retention_days;
  uploadOpen.value = true;
}
function reset() {
  ++generation;
  releaseMedia();
  pending.value = undefined;
  reserved.value = undefined;
  localFile.value = undefined;
  title.value = "";
  recordId.value = undefined;
  uploadError.value = "";
  requestingReset();
}
function requestingReset() {
  askingMic.value = false;
  requestKey = newKey();
  requestBody = "";
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  accept(file);
}
function accept(file: File) {
  const extension = (file.name.split(".").at(-1) || "").toLowerCase();
  if (!audioTypes[extension] || !file.size || file.size > (info.value?.max_audio_bytes || 0)) {
    uploadError.value = "请选择大小在允许范围内的 WAV、MP3、M4A、WebM 或 OGG 音频。";
    return;
  }
  if (reserved.value && reserved.value !== pending.value) {
    reserved.value = undefined;
    requestingReset();
  }
  localFile.value = file;
  if (!title.value) title.value = file.name.replace(/\.[^.]+$/, "").slice(0, 150);
  uploadError.value = "";
}
function releaseMedia() {
  if (clock !== undefined) window.clearInterval(clock);
  clock = undefined;
  if (recorder) {
    recorder.onstop = recorder.ondataavailable = recorder.onerror = null;
    if (recorder.state !== "inactive") recorder.stop();
  }
  stream?.getTracks().forEach((track) => track.stop());
  stream = undefined;
  recorder = undefined;
  capturing.value = false;
}
function beforeClose(done: () => void) {
  if (working.value || capturing.value) return;
  ++generation;
  releaseMedia();
  done();
}
async function start() {
  if (!canRecord.value || working.value || askingMic.value || !info.value) return;
  const token = ++generation;
  const limit = info.value.max_audio_bytes;
  askingMic.value = true;
  uploadError.value = "";
  try {
    const microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (token !== generation || disposed) {
      microphone.getTracks().forEach((track) => track.stop());
      return;
    }
    stream = microphone;
    const mimeType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find(
      (value) => MediaRecorder.isTypeSupported(value)
    );
    const device = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    recorder = device;
    const chunks: Blob[] = [];
    let size = 0;
    device.ondataavailable = (event) => {
      size += event.data.size;
      if (size <= limit && event.data.size) chunks.push(event.data);
      if (size >= limit && device.state === "recording") device.stop();
    };
    device.onerror = () => {
      releaseMedia();
      uploadError.value = "录音设备出现问题，请重试或上传文件。";
    };
    device.onstop = () => {
      const type = device.mimeType.split(";")[0];
      const extension = type === "audio/mp4" ? "m4a" : type === "audio/ogg" ? "ogg" : "webm";
      releaseMedia();
      if (!chunks.length || size > limit) {
        uploadError.value = "录音为空或已超过大小限制，请缩短录音后重试。";
        return;
      }
      accept(
        new File(
          chunks,
          "会议录音-" +
            new Date().toISOString().slice(0, 16).replace("T", "-").replace(":", "") +
            "." +
            extension,
          { type }
        )
      );
    };
    device.start(1000);
    capturing.value = true;
    elapsed.value = 0;
    const started = Date.now();
    clock = window.setInterval(
      () => (elapsed.value = Math.floor((Date.now() - started) / 1000)),
      500
    );
  } catch {
    releaseMedia();
    uploadError.value = "无法使用麦克风，请检查浏览器权限或选择已有音频文件。";
  } finally {
    if (token === generation) askingMic.value = false;
  }
}
function stop() {
  if (recorder?.state === "recording") recorder.stop();
}
async function upload() {
  const file = localFile.value;
  if (!file || working.value || capturing.value) return;
  const mediaType = audioTypes[(file.name.split(".").at(-1) || "").toLowerCase()];
  if (!mediaType) return;
  working.value = true;
  uploadError.value = "";
  try {
    let row = pending.value || reserved.value;
    if (!row) {
      const data = {
        title: title.value.trim(),
        media_type: mediaType,
        byte_size: file.size,
        sha256: await sha256(await file.arrayBuffer()),
        retention_days: retention.value,
        record_id: recordId.value || null,
      };
      const fingerprint = JSON.stringify(data);
      if (requestBody && requestBody !== fingerprint) requestKey = newKey();
      requestBody = fingerprint;
      row = await api<Recording>(path, {
        method: "post",
        data,
        headers: { "Idempotency-Key": requestKey },
      });
      reserved.value = row;
    }
    if (row.byte_size !== file.size || row.media_type !== mediaType) {
      uploadError.value = "请选择与待上传记录对应的原录音文件。";
      return;
    }
    if (row.status !== "ready") {
      const target = path + "/" + row.id;
      await api(target + "/content", {
        method: "put",
        data: file,
        timeout: 120_000,
        headers: { "Content-Type": "application/octet-stream" },
      });
      await api(target + "/confirm", { method: "post" });
    }
    uploadOpen.value = false;
    await load(0);
  } catch {
    uploadError.value = "上传未完成，可用同一份音频重试。";
  } finally {
    working.value = false;
  }
}
onMounted(() => void load(0));
onBeforeUnmount(() => {
  disposed = true;
  ++generation;
  releaseMedia();
});
</script>

<style scoped>
.recordings {
  display: grid;
  gap: 0.65rem;
  overflow-wrap: anywhere;
}
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
.recordings p {
  margin: 0.25rem 0;
}
.recordings ul {
  margin: 0;
  padding-left: 1.25rem;
}
.recordings li {
  margin: 0.4rem 0;
}
.recording-status {
  color: var(--el-color-danger);
  font-weight: 600;
}
</style>
