<template>
  <section v-loading="loading" class="dispatch">
    <p v-if="failed" role="alert">调度回执加载失败。</p>
    <p v-else-if="!rows.length && !loading">此版本没有收件人。</p>
    <ul>
      <li v-for="row in rows" :key="row.id">
        <strong>{{ row.name || "人员 #" + row.user_id }}</strong>
        <p>
          {{ dispatchLabel(row)
          }}<span v-if="row.responded_at"> · {{ dateTime(row.responded_at) }}</span>
        </p>
        <p v-if="row.response_note">{{ row.response_note }}</p>
        <p v-if="row.reminded_at">催办 {{ dateTime(row.reminded_at) }}</p>
        <p v-if="row.escalated_at">升级 {{ dateTime(row.escalated_at) }}</p>
        <div v-if="canFollowup && row.response !== 'confirmed'" class="actions">
          <ElButton v-if="!row.reminded_at" :disabled="busy" @click="followup(row, 'remind')"
            >站内催办</ElButton
          >
          <ElButton v-if="!row.escalated_at" :disabled="busy" @click="followup(row, 'escalate')"
            >登记升级</ElButton
          >
        </div>
      </li>
    </ul>
    <div class="actions">
      <ElButton :disabled="busy" @click="load(offset)">刷新</ElButton>
      <ElButton v-if="offset" :disabled="loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton v-if="more" :disabled="loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
    <h4>任务到场确认</h4>
    <p v-if="!arrivals.length">暂无任务到场记录。</p>
    <ul v-else>
      <li v-for="row in arrivals" :key="row.task_key + ':' + row.user_id">
        {{ tasks.find((task) => task.key === row.task_key)?.title || row.task_key }} ·
        {{ people.find((member) => member.id === row.user_id)?.name || "人员 #" + row.user_id }} ·
        {{ dateTime(row.arrived_at) }}
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import { dispatchLabel, type Arrival, type Dispatch, type Page } from "./field-types";
import type { Task } from "./schedule-types";

const props = defineProps<{
  meetingId: number;
  number: number;
  tasks: Task[];
  people: { id: number; name: string }[];
}>();
const base = "/meetings/" + props.meetingId + "/field-schedule";
const rows = ref<Dispatch[]>([]);
const arrivals = ref<Arrival[]>([]);
const loading = ref(false);
const failed = ref(false);
const busy = ref(false);
const canFollowup = ref(false);
const offset = ref(0);
const more = ref(false);

function dateTime(value: string) {
  return new Date(value).toLocaleString();
}

async function load(start: number) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Dispatch> & { arrivals: Arrival[]; can_followup: boolean }>(
      base + "/" + props.number + "/dispatch",
      { params: { offset: start } }
    );
    rows.value = result.items;
    arrivals.value = result.arrivals;
    canFollowup.value = result.can_followup;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function followup(row: Dispatch, action: "remind" | "escalate") {
  const reason = await actionReason(
    action === "remind" ? "站内催办" : "登记升级",
    "填写跟进说明",
    250
  );
  if (!reason || busy.value) return;
  busy.value = true;
  try {
    await api(base + "/dispatch/" + row.id + "/followup", {
      method: "post",
      data: { reason, action },
    });
    await load(offset.value);
  } catch {
    // The request client presents server errors.
  } finally {
    busy.value = false;
  }
}
onMounted(() => void load(0));
</script>

<style scoped>
.dispatch ul {
  list-style: none;
  padding: 0;
}
.dispatch li {
  padding: 0.6rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.dispatch p {
  margin: 0.35rem 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
</style>
