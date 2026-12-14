<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <template v-if="!task">
      <ElFormItem label="来源纪要">
        <ElSelect v-model="minuteId" @change="loadSource">
          <ElOption
            v-for="row in versions"
            :key="row.id"
            :value="row.id"
            :label="'第 ' + row.number + ' 版'"
          />
        </ElSelect>
        <ElButton v-if="more" link @click="loadVersions(offset + 50)">更早版本</ElButton>
      </ElFormItem>
      <p v-if="!versions.length">需要先确认一份含会议决定的纪要。</p>
      <ElFormItem v-if="minute" label="会议决定">
        <ElSelect v-model="decisionIndex" :disabled="loading">
          <ElOption
            v-for="(text, index) in minute.body.decisions"
            :key="index"
            :value="index"
            :label="text"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem v-if="minute?.source?.segments.length" label="来源片段（选填）">
        <ElSelect v-model="segmentIndex" clearable>
          <ElOption
            v-for="segment in minute.source.segments"
            :key="segment.index"
            :value="segment.index"
            :label="
              '第 ' + (segment.index + 1) + ' 段 · ' + (segment.start_ms / 1000).toFixed(1) + ' 秒'
            "
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="任务标题"><ElInput v-model="title" maxlength="150" /></ElFormItem>
      <ElFormItem label="办理要求"
        ><ElInput v-model="instruction" maxlength="2000" type="textarea"
      /></ElFormItem>
    </template>
    <ElFormItem label="责任人"
      ><AssessmentPeople v-model="assignee" :path="path + '/people'"
    /></ElFormItem>
    <ElFormItem label="复核人"
      ><AssessmentPeople v-model="reviewer" :path="path + '/people'"
    /></ElFormItem>
    <ElFormItem label="办理期限"
      ><ElDatePicker v-model="due" type="date" value-format="YYYY-MM-DD"
    /></ElFormItem>
    <ElFormItem v-if="task" label="调整依据"
      ><ElInput v-model="note" maxlength="500" type="textarea"
    /></ElFormItem>
    <ElButton type="primary" native-type="submit" :disabled="!ready || loading" :loading="saving">
      {{ task ? "保存调整" : "派发任务" }}
    </ElButton>
  </ElForm>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import AssessmentPeople from "../assessment/assessment-people.vue";
import { api, newKey } from "../archive/intake";
import type { Task } from "./decision-types";

type Version = { id: number; number: number; confirmed_at: string | null };
type Minute = {
  body: { decisions: string[] };
  source?: { segments: { index: number; start_ms: number }[] };
};
const props = defineProps<{ meetingId: number; task?: Task }>();
const emit = defineEmits<{ saved: [number] }>();
const path = "/meetings/" + props.meetingId + "/decisions";
const minutesPath = "/meetings/" + props.meetingId + "/minutes";
const assignee = ref(props.task?.assignee_id);
const reviewer = ref(props.task?.reviewer_id);
const due = ref(props.task?.due_on ?? "");
const note = ref("");
const title = ref("");
const instruction = ref("");
const versions = ref<Version[]>([]);
const minuteId = ref<number>();
const minute = ref<Minute>();
const decisionIndex = ref<number>();
const segmentIndex = ref<number>();
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const saving = ref(false);
const ready = computed(
  () =>
    assignee.value &&
    reviewer.value &&
    assignee.value !== reviewer.value &&
    due.value &&
    (props.task
      ? note.value.trim()
      : minuteId.value &&
        decisionIndex.value != null &&
        title.value.trim() &&
        instruction.value.trim())
);
let key = newKey();
let body = "";
let request = 0;
async function loadVersions(start: number) {
  if (loading.value) return;
  loading.value = true;
  try {
    const rows = await api<{ items: Version[]; has_more: boolean }>(minutesPath, {
      params: { offset: start },
    });
    versions.value.push(...rows.items.filter((row) => row.confirmed_at));
    more.value = rows.has_more;
    offset.value = start;
  } catch {
    more.value = false;
  } finally {
    loading.value = false;
  }
}
async function loadSource(id: number) {
  const sequence = ++request;
  loading.value = true;
  minute.value = undefined;
  decisionIndex.value = undefined;
  segmentIndex.value = undefined;
  try {
    const row = await api<Minute>(minutesPath + "/versions/" + id);
    if (sequence === request) minute.value = row;
  } catch {
    // Select another confirmed source.
  } finally {
    if (sequence === request) loading.value = false;
  }
}
async function save() {
  if (!ready.value || saving.value) return;
  const assignment = {
    assignee_id: assignee.value,
    reviewer_id: reviewer.value,
    due_on: due.value,
  };
  const data = props.task
    ? { ...assignment, revision: props.task.revision, note: note.value.trim() }
    : {
        ...assignment,
        minutes_id: minuteId.value,
        decision_index: decisionIndex.value,
        segment_index: segmentIndex.value ?? null,
        title: title.value.trim(),
        instruction: instruction.value.trim(),
      };
  const fingerprint = JSON.stringify(data);
  if (body && body !== fingerprint) key = newKey();
  body = fingerprint;
  saving.value = true;
  try {
    const row = await api<Task>(props.task ? path + "/" + props.task.id + "/reassign" : path, {
      method: "post",
      data,
      headers: props.task ? undefined : { "Idempotency-Key": key },
    });
    emit("saved", row.id);
  } catch {
    // Preserve task fields for retry.
  } finally {
    saving.value = false;
  }
}
onMounted(() => {
  if (!props.task) void loadVersions(0);
});
</script>
