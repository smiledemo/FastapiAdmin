<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <div class="fields">
      <ElFormItem label="会议名称"><ElInput v-model="form.title" maxlength="150" /></ElFormItem>
      <ElFormItem label="地点或线上会议入口"
        ><ElInput v-model="form.location" maxlength="200"
      /></ElFormItem>
      <ElFormItem label="开始时间">
        <ElInput v-model="form.starts_at" type="datetime-local" aria-label="开始时间" />
      </ElFormItem>
      <ElFormItem label="结束时间">
        <ElInput v-model="form.ends_at" type="datetime-local" aria-label="结束时间" />
      </ElFormItem>
    </div>
    <template v-if="!detail && options">
      <div class="fields">
        <ElFormItem label="承办科室">
          <ElSelect v-model="department" filterable>
            <ElOption
              v-for="entry in options.departments"
              :key="entry.id"
              :value="entry.id"
              :label="entry.name"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="院区">
          <ElSelect v-model="campus" clearable>
            <ElOption
              v-for="entry in options.campuses"
              :key="entry.id"
              :value="entry.id"
              :label="entry.name"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="密级">
          <ElSelect v-model="classification">
            <ElOption :value="0" label="普通" />
            <ElOption v-if="options.max_classification >= 1" :value="1" label="内部" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="关联项目类型">
          <ElSelect v-model="businessType" clearable placeholder="选填" @change="changeProjectType">
            <ElOption value="LARGE_HOSPITAL_INSPECTION" label="大型医院巡查" />
            <ElOption value="TERTIARY_HOSPITAL_ACCREDITATION" label="三级医院等级评审" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-if="businessType" label="关联项目">
          <ElSelect v-model="projectId" :loading="projectLoading" filterable>
            <ElOption
              v-for="entry in projects"
              :key="entry.id"
              :value="entry.id"
              :label="entry.title"
            />
          </ElSelect>
          <ElButton
            v-if="projectMore"
            link
            :disabled="projectLoading"
            @click="loadProjects(projects.length)"
            >更多项目</ElButton
          >
        </ElFormItem>
      </div>
    </template>
    <h4>会议议程</h4>
    <ol v-if="agenda.length" class="agenda">
      <li v-for="(entry, index) in agenda" :key="entry.key">
        <div class="fields">
          <ElFormItem label="议程主题"
            ><ElInput v-model="entry.title" maxlength="150"
          /></ElFormItem>
          <ElFormItem label="预计时长（分钟）"
            ><ElInputNumber v-model="entry.minutes" :min="1" :max="1440" :precision="0"
          /></ElFormItem>
          <ElFormItem v-if="detail?.participants.length" label="发言人">
            <ElSelect v-model="entry.presenter_id" clearable :value-on-clear="null">
              <ElOption
                v-for="person in detail.participants"
                :key="person.user_id"
                :value="person.user_id"
                :label="person.name"
              />
            </ElSelect>
          </ElFormItem>
        </div>
        <div class="buttons">
          <ElButton link :disabled="index === 0" @click="move(index, -1)">上移</ElButton>
          <ElButton link :disabled="index === agenda.length - 1" @click="move(index, 1)"
            >下移</ElButton
          >
          <ElButton link type="danger" @click="agenda.splice(index, 1)">移除</ElButton>
        </div>
      </li>
    </ol>
    <p v-if="durationInvalid" role="alert">结束时间须晚于开始时间，议程总时长须在会议时段内。</p>
    <div class="buttons">
      <ElButton :disabled="agenda.length >= 40" @click="add">新增议程</ElButton>
      <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!ready"
        >保存会议计划</ElButton
      >
    </div>
  </ElForm>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api, newKey } from "../archive/intake";
import type { BusinessType, Page, Project } from "../assessment/types";
import type { Agenda, Detail, Meeting, Options } from "./types";

const props = defineProps<{ detail?: Detail; options?: Options }>();
const emit = defineEmits<{ saved: [number] }>();
function localDate(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
const form = reactive({
  title: props.detail?.title ?? "",
  location: props.detail?.location ?? "",
  starts_at: localDate(props.detail?.starts_at),
  ends_at: localDate(props.detail?.ends_at),
});
const department = ref(props.options?.departments[0]?.id);
const campus = ref<number>();
const classification = ref(Math.min(1, props.options?.max_classification ?? 0));
const businessType = ref<BusinessType>();
const projectId = ref<number>();
const projects = ref<Project[]>([]);
const projectLoading = ref(false);
const projectMore = ref(false);
const saving = ref(false);
const agenda = ref((props.detail?.agenda ?? []).map((row) => ({ ...row, key: newKey() })));
const durationInvalid = computed(() => {
  if (!form.starts_at || !form.ends_at) return false;
  const duration = new Date(form.ends_at).getTime() - new Date(form.starts_at).getTime();
  return (
    duration <= 0 ||
    agenda.value.reduce((sum, row) => sum + (row.minutes || 0), 0) * 60000 > duration
  );
});
const ready = computed(
  () =>
    form.title.trim() &&
    form.location.trim() &&
    form.starts_at &&
    form.ends_at &&
    !durationInvalid.value &&
    (props.detail || department.value) &&
    (!businessType.value || projectId.value) &&
    agenda.value.every((row) => row.title.trim() && row.minutes > 0)
);
let previous = "";
let requestKey = newKey();
let projectRequest = 0;
function changeProjectType() {
  ++projectRequest;
  projects.value = [];
  projectId.value = undefined;
  projectMore.value = false;
  projectLoading.value = false;
  if (businessType.value) void loadProjects(0);
}
async function loadProjects(offset: number) {
  const request = ++projectRequest;
  projectLoading.value = true;
  try {
    const result = await api<Page<Project>>(`/assessments/${businessType.value}/projects`, {
      params: { offset },
    });
    if (request !== projectRequest) return;
    projects.value = offset ? [...projects.value, ...result.items] : result.items;
    projectMore.value = result.has_more;
  } catch {
    if (request === projectRequest) projectMore.value = false;
  } finally {
    if (request === projectRequest) projectLoading.value = false;
  }
}
function add() {
  agenda.value.push({ title: "", minutes: 10, presenter_id: null, key: newKey() });
}
function move(index: number, step: number) {
  const current = agenda.value[index];
  const next = agenda.value[index + step];
  if (!current || !next) return;
  agenda.value.splice(index + step, 1, current);
  agenda.value.splice(index, 1, next);
}
async function save() {
  if (saving.value || !ready.value) return;
  const entries: Agenda[] = agenda.value.map(({ title, minutes, presenter_id }) => ({
    title,
    minutes,
    presenter_id,
  }));
  const plan = {
    title: form.title.trim(),
    location: form.location.trim(),
    starts_at: new Date(form.starts_at).toISOString(),
    ends_at: new Date(form.ends_at).toISOString(),
    agenda: entries,
  };
  const id = props.detail?.id;
  const data = id
    ? { ...plan, revision: props.detail?.revision }
    : {
        ...plan,
        owner_dept_id: department.value,
        campus_id: campus.value || null,
        classification: classification.value,
        project_id: projectId.value || null,
      };
  const fingerprint = JSON.stringify(data);
  if (previous && previous !== fingerprint) requestKey = newKey();
  previous = fingerprint;
  saving.value = true;
  try {
    const result = await api<Meeting>(id ? `/meetings/${id}/plan` : "/meetings", {
      method: id ? "put" : "post",
      data,
      headers: id ? undefined : { "Idempotency-Key": requestKey },
    });
    emit("saved", result.id);
  } catch {
    // Keep the plan available for correction or retry.
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr));
  gap: 0 0.75rem;
}
.agenda {
  padding-left: 1.25rem;
}
.agenda li {
  margin-bottom: 0.85rem;
}
.buttons {
  display: flex;
  gap: 0.45rem;
  flex-wrap: wrap;
}
.buttons :deep(.el-button) {
  margin: 0;
}
</style>
