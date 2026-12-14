<template>
  <section v-loading="loading">
    <ElCheckbox v-model="unread" @change="load(0)">仅显示未读</ElCheckbox>
    <p v-if="failed" role="alert">
      通知加载失败。<ElButton link @click="load(offset)">重试</ElButton>
    </p>
    <p v-else-if="!rows.length">{{ schedule ? "暂无排程通知。" : "暂无决议通知。" }}</p>
    <ul v-else class="notices">
      <li v-for="row in rows" :key="row.id">
        <strong>{{
          schedule ? "现场日程已调整" : noticeLabels[row.kind || ""] || "会议决议"
        }}</strong>
        <span> · {{ new Date(row.delivered_at || row.created_at || "").toLocaleString() }}</span>
        <p>
          {{ row.title ?? "当前不可访问" }}<span v-if="row.number"> · 第 {{ row.number }} 版</span>
        </p>
        <ElButton
          v-if="row.meeting_id && (schedule || row.task_id)"
          link
          type="primary"
          :disabled="reading"
          @click="read(row, true)"
          >{{ schedule ? "打开日程" : "打开任务" }}</ElButton
        >
        <ElButton
          v-if="row.unread ?? !row.read_at"
          link
          :disabled="reading"
          @click="read(row, false)"
          >标为已读</ElButton
        >
      </li>
    </ul>
    <div v-if="offset || more">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import { noticeLabels } from "./decision-types";

type Notice = {
  id: number;
  kind?: string;
  title: string | null;
  meeting_id: number | null;
  task_id: number | null;
  delivered_at?: string;
  created_at?: string;
  number?: number | null;
  read_at: string | null;
  unread?: boolean;
};
const props = defineProps<{ schedule?: boolean }>();
const emit = defineEmits<{ open: [number, number?] }>();
const path = props.schedule ? "/meetings/schedule-notices" : "/meetings/decision-notices";
const rows = ref<Notice[]>([]);
const offset = ref(0);
const unread = ref(true);
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
const reading = ref(false);
let sequence = 0;
async function load(start: number) {
  const request = ++sequence;
  loading.value = true;
  failed.value = false;
  try {
    const page = await api<{ items: Notice[]; has_more: boolean }>(path + "/inbox", {
      params: { offset: start, unread: unread.value },
    });
    if (request !== sequence) return;
    rows.value = page.items;
    offset.value = start;
    more.value = page.has_more;
  } catch {
    if (request === sequence) failed.value = true;
  } finally {
    if (request === sequence) loading.value = false;
  }
}
async function read(row: Notice, open: boolean) {
  if (reading.value) return;
  reading.value = true;
  try {
    if (row.unread ?? !row.read_at) await api(path + "/" + row.id + "/read", { method: "post" });
    if (open && row.meeting_id && (props.schedule || row.task_id))
      emit("open", row.meeting_id, row.task_id ?? undefined);
    else await load(0);
  } catch {
    // The request client displays the error and leaves the receipt available for retry.
  } finally {
    reading.value = false;
  }
}
onMounted(() => void load(0));
</script>
<style scoped>
.notices {
  list-style: none;
  padding: 0;
  overflow-wrap: anywhere;
}
.notices li {
  padding: 0.65rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
}
.notices p {
  margin: 0.25rem 0;
}
</style>
