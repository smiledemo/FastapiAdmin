<template>
  <section class="meetings" v-loading="loading">
    <div class="actions">
      <ElButton v-if="options?.can_create" type="primary" @click="createOpen = true"
        >新建会议</ElButton
      >
      <ElSelect
        v-model="status"
        aria-label="会议状态"
        placeholder="全部状态"
        clearable
        @change="load(0)"
      >
        <ElOption v-for="(label, value) in states" :key="value" :value="value" :label="label" />
      </ElSelect>
      <ElCheckbox v-model="mine" @change="load(0)">仅我参会</ElCheckbox>
      <ElButton @click="inboxOpen = true">决议通知</ElButton>
      <ElButton @click="scheduleInboxOpen = true">排程通知</ElButton>
      <ElButton @click="refresh">刷新</ElButton>
    </div>
    <p v-if="failed" role="alert">会议列表加载失败，请刷新重试。</p>
    <p v-else-if="!items.length && !loading">当前没有可查看的会议。</p>
    <ul v-else class="list">
      <li v-for="item in items" :key="item.id">
        <div>
          <ElButton link type="primary" @click="open(item.id)">{{ item.title }}</ElButton>
          <p>{{ new Date(item.starts_at).toLocaleString() }} · {{ item.location }}</p>
        </div>
        <ElTag>{{ states[item.status] }}</ElTag>
      </li>
    </ul>
    <div v-if="offset || more" class="actions">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>

    <ElDialog v-model="createOpen" title="新建会议" width="min(94vw, 760px)" destroy-on-close>
      <MeetingPlan v-if="createOpen && options" :options="options" @saved="created" />
    </ElDialog>
    <ElDialog v-model="inboxOpen" title="决议通知" width="min(94vw, 640px)" destroy-on-close>
      <DecisionInbox v-if="inboxOpen" @open="openNotice" />
    </ElDialog>
    <ElDialog
      v-model="scheduleInboxOpen"
      title="排程通知"
      width="min(94vw, 640px)"
      destroy-on-close
    >
      <DecisionInbox v-if="scheduleInboxOpen" schedule @open="openScheduleNotice" />
    </ElDialog>
    <ElDialog v-model="detailOpen" title="会议详情" width="min(94vw, 900px)" destroy-on-close>
      <MeetingDetail
        v-if="detailOpen && selected"
        :id="selected"
        :key="selected + ':' + (decisionTarget || 0) + ':' + scheduleTarget"
        :decision-target="decisionTarget"
        :schedule-target="scheduleTarget"
        @changed="load(offset)"
        @archive="openArchive"
      />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { inject, onMounted, ref, watch } from "vue";
import { api } from "../archive/intake";
import type { Page } from "../assessment/types";
import MeetingDetail from "./detail.vue";
import DecisionInbox from "./decision-inbox.vue";
import MeetingPlan from "./plan.vue";
import { states, type Meeting, type MeetingState, type Options } from "./types";

import { portalLinks } from "../portal-links";

const props = defineProps<{ noticeTarget?: { kind: "decision" | "schedule" } }>();
const links = inject(portalLinks);
const options = ref<Options>();
const emit = defineEmits<{ archive: [number] }>();
const items = ref<Meeting[]>([]);
const status = ref<MeetingState>();
const mine = ref(false);
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
const createOpen = ref(false);
const detailOpen = ref(false);
const selected = ref<number>();
const inboxOpen = ref(false);
const scheduleInboxOpen = ref(false);
const decisionTarget = ref<number>();
const scheduleTarget = ref(false);
function openNotice(meetingId: number, taskId?: number) {
  inboxOpen.value = false;
  open(meetingId, taskId);
}
function openScheduleNotice(meetingId: number) {
  scheduleInboxOpen.value = false;
  open(meetingId, undefined, true);
}
function openArchive(id: number) {
  detailOpen.value = false;
  emit("archive", id);
}
let sequence = 0;
async function load(start: number) {
  const request = ++sequence;
  loading.value = true;
  failed.value = false;
  try {
    const rows = await api<Page<Meeting>>("/meetings", {
      params: { offset: start, status: status.value || undefined, mine: mine.value },
    });
    if (request !== sequence) return;
    items.value = rows.items;
    offset.value = start;
    more.value = rows.has_more;
  } catch {
    if (request !== sequence) return;
    failed.value = true;
    items.value = [];
  } finally {
    if (request === sequence) loading.value = false;
  }
}
async function loadOptions() {
  try {
    options.value = await api<Options>("/meetings/options");
  } catch {
    options.value = undefined;
  }
}
function refresh() {
  void Promise.all([loadOptions(), load(offset.value)]);
}
function open(id: number, taskId?: number, schedule = false) {
  selected.value = id;
  decisionTarget.value = taskId;
  scheduleTarget.value = schedule;
  detailOpen.value = true;
}
function created(id: number) {
  createOpen.value = false;
  void load(0);
  open(id);
}
watch(
  () => props.noticeTarget,
  (target) => {
    scheduleInboxOpen.value = target?.kind === "schedule";
    inboxOpen.value = target?.kind === "decision";
  },
  { immediate: true }
);
watch(
  () => links?.active.value,
  (active) => {
    if (active !== "meetings") {
      detailOpen.value = false;
      scheduleInboxOpen.value = false;
      inboxOpen.value = false;
    }
  }
);
onMounted(refresh);
</script>

<style scoped>
.meetings {
  display: grid;
  gap: 0.75rem;
  min-height: 6rem;
}
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.actions :deep(.el-select) {
  width: min(100%, 10rem);
}
.actions :deep(.el-button) {
  margin: 0;
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.list li {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.6rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.list li :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
}
.list p {
  margin: 0.25rem 0 0;
}
</style>
