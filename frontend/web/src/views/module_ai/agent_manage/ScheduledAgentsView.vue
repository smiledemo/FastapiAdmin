<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { message, Modal } from "../extensions/components/support";
import { onBeforeRouteLeave, useRouter } from "vue-router";

import { scheduledAgentApi } from "./api";
import ScheduledAgentEditor from "./ScheduledAgentEditor.vue";
import { createRetriableRequestIds, createScheduledAgentAutosave } from "./scheduledAgentAutosave";
import { useAgentStore } from "./store";
import { describeSchedule, parseCronExpression } from "./scheduleFrequency";

const router = useRouter();
const agentStore = useAgentStore();
const jobs = ref([]);
const loading = ref(false);
const saving = ref(false);
const listError = ref("");
const editorError = ref("");
const saveState = ref("idle");
const selectedJobId = ref("");
const creatingDraft = ref(false);
const activeActionId = ref("");
const searchQuery = ref("");
const statusFilter = ref("all");
const runNowRequests = createRetriableRequestIds();
const ACCEPTED_RUN_NOW_STATUSES = new Set([
  "dispatching",
  "submitted",
  "queued",
  "dispatched",
  "pending",
  "running",
]);
const RUN_STATUS_LABELS = {
  dispatching: "提交中",
  submitted: "已提交",
  queued: "排队中",
  dispatched: "已派发",
  pending: "等待中",
  running: "运行中",
  completed: "已完成",
  skipped: "已跳过",
  failed: "失败",
  rejected: "已拒绝",
  cancelled: "已取消",
  interrupted: "已中断",
};

const availableAgents = computed(() =>
  (agentStore.agents || []).filter((agent) => !agent.is_subagent)
);
const selectedJob = computed(
  () => jobs.value.find((job) => job.id === selectedJobId.value) || null
);
const detailOpen = computed(() => creatingDraft.value || Boolean(selectedJob.value));
const detailStatusLabel = computed(() => {
  if (creatingDraft.value) return "新任务";
  return selectedJob.value?.enabled ? "已开启" : "已暂停";
});

const filteredJobs = computed(() => {
  const query = searchQuery.value.trim().toLocaleLowerCase();
  return jobs.value.filter((job) => {
    if (statusFilter.value === "enabled" && !job.enabled) return false;
    if (statusFilter.value === "paused" && job.enabled) return false;
    if (!query) return true;
    return [job.name, job.prompt, agentLabel(job), scheduleLabel(job)]
      .filter(Boolean)
      .some((value) => String(value).toLocaleLowerCase().includes(query));
  });
});

const filterOptions = computed(() => [
  { value: "all", label: "全部", count: jobs.value.length },
  { value: "enabled", label: "已开启", count: jobs.value.filter((job) => job.enabled).length },
  { value: "paused", label: "已暂停", count: jobs.value.filter((job) => !job.enabled).length },
]);

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true;
  listError.value = "";
  try {
    jobs.value = (await scheduledAgentApi.list()).jobs || [];
    if (selectedJobId.value && !jobs.value.some((job) => job.id === selectedJobId.value)) {
      selectedJobId.value = "";
    }
  } catch (error) {
    listError.value = error.message || "加载定时任务失败";
  } finally {
    if (!silent) loading.value = false;
  }
}

function scheduleLabel(job) {
  return describeSchedule(parseCronExpression(job.cron_expression));
}

function agentLabel(job) {
  return (
    availableAgents.value.find((agent) => (agent.slug || agent.id) === job.agent_slug)?.name ||
    job.agent_slug
  );
}

const autosave = createScheduledAgentAutosave({
  persist: ({ jobId, payload, requestId }) =>
    jobId
      ? scheduledAgentApi.update(jobId, payload)
      : scheduledAgentApi.create({ ...payload, request_id: requestId }),
  onPersisted(savedJob, { created, finalizeDraft }) {
    if (created) jobs.value = [{ ...savedJob, runs: [] }, ...jobs.value];
    else {
      jobs.value = jobs.value.map((job) =>
        job.id === savedJob.id ? { ...job, ...savedJob, runs: job.runs || [] } : job
      );
    }
    if (finalizeDraft) {
      creatingDraft.value = false;
      selectedJobId.value = savedJob.id;
    }
  },
  onState(next) {
    saveState.value = next.state;
    saving.value = next.saving;
    editorError.value = next.error;
  },
});

function flushAutoSave() {
  return autosave.flush();
}

function queueAutoSave(change) {
  autosave.queue(change, selectedJob.value?.id);
}

async function selectJob(job) {
  if (!(await flushAutoSave())) return;
  creatingDraft.value = false;
  selectedJobId.value = job.id;
  autosave.leaveEditor();
}

async function openCreate() {
  if (!(await flushAutoSave())) return;
  autosave.beginDraft();
  creatingDraft.value = true;
  selectedJobId.value = "";
}

async function closeDetail() {
  const discardingInvalidDraft = creatingDraft.value && autosave.canDiscardInvalidDraft();
  if (!discardingInvalidDraft && !(await flushAutoSave())) return;
  creatingDraft.value = false;
  selectedJobId.value = "";
  autosave.leaveEditor();
}

async function runAction(job, action, fallback) {
  if (!(await flushAutoSave())) return null;
  activeActionId.value = job.id;
  try {
    const result = await action();
    await load({ silent: true });
    return result;
  } catch (error) {
    message.error(error.message || fallback);
    return null;
  } finally {
    activeActionId.value = "";
  }
}

function toggle(job) {
  return runAction(
    job,
    () => scheduledAgentApi.update(job.id, { enabled: !job.enabled }),
    "更新任务状态失败"
  );
}

async function runNow(job) {
  if (!(await flushAutoSave())) return;
  activeActionId.value = job.id;
  const requestId = runNowRequests.get(job.id);
  try {
    const run = await scheduledAgentApi.runNow(job.id, requestId);
    runNowRequests.complete(job.id);
    await load({ silent: true });
    if (ACCEPTED_RUN_NOW_STATUSES.has(run.status)) {
      message.success("已创建一次立即运行");
    } else if (run.status === "skipped") {
      message.warning(run.error_message || "本次运行已跳过");
    } else {
      message.error(run.error_message || `立即运行状态：${run.status || "未知"}`);
    }
  } catch (error) {
    message.error(error.message || "立即运行失败");
  } finally {
    activeActionId.value = "";
  }
}

function remove(job) {
  Modal.confirm({
    title: "删除定时任务？",
    content: "删除只会停止未来触发，不会删除已经产生的 AgentRun。",
    okText: "删除",
    cancelText: "取消",
    okType: "danger",
    async onOk() {
      const removed = await runAction(
        job,
        () => scheduledAgentApi.remove(job.id),
        "删除定时任务失败"
      );
      if (removed !== null) await closeDetail();
    },
  });
}

function formatRunTime(value) {
  if (!value) return "等待调度";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function runStatusLabel(run) {
  return RUN_STATUS_LABELS[run.status] || run.status;
}

function runStatusTone(run) {
  if (run.status === "completed") return "success";
  if (["failed", "rejected", "cancelled", "interrupted"].includes(run.status)) return "danger";
  if (run.status === "skipped") return "warning";
  return "active";
}

function canOpenConversation(run) {
  return Boolean(run.conversation_available && run.thread_id);
}

async function openConversation(run) {
  if (!canOpenConversation(run)) return;
  if (!(await flushAutoSave())) return;
  await router.push({ name: "ManagedAgentChat", query: { thread_id: run.thread_id } });
}

function runRecordLabel(run) {
  const trigger = run.trigger === "manual" ? "手动运行" : "定时运行";
  const availability = canOpenConversation(run) ? "打开对应对话" : "没有可用对话";
  return `${trigger}，${runStatusLabel(run)}，${formatRunTime(run.scheduled_for)}，${availability}`;
}

watch([searchQuery, statusFilter], () => {
  if (!selectedJob.value) return;
  if (!filteredJobs.value.some((job) => job.id === selectedJob.value.id)) void closeDetail();
});

onMounted(async () => {
  if (!agentStore.isInitialized) await agentStore.initialize();
  await load();
});

onBeforeRouteLeave(() => flushAutoSave());

defineExpose({ beforeLeave: flushAutoSave, loading, saving });
</script>
<template>
  <section class="schedules">
    <aside class="schedule-list">
      <div class="manage-toolbar">
        <ElInput v-model="searchQuery" placeholder="搜索已安排任务" clearable /><ElButton
          :disabled="loading"
          @click="load()"
          >刷新</ElButton
        ><ElButton type="primary" @click="openCreate">新建任务</ElButton>
      </div>
      <ElAlert v-if="listError" :title="listError" type="error" :closable="false" /><ElRadioGroup
        v-model="statusFilter"
        ><ElRadioButton v-for="option in filterOptions" :key="option.value" :value="option.value"
          >{{ option.label }} {{ option.count }}</ElRadioButton
        ></ElRadioGroup
      >
      <div v-loading="loading">
        <ElEmpty
          v-if="!filteredJobs.length && !loading"
          :description="jobs.length ? '没有匹配的任务' : '还没有定时任务'"
        /><button
          v-for="job in filteredJobs"
          :key="job.id"
          class="task-row"
          :class="{ selected: selectedJobId === job.id }"
          @click="selectJob(job)"
        >
          <strong>{{ job.name }}</strong
          ><small>{{ scheduleLabel(job) }}</small
          ><ElTag :type="job.enabled ? 'success' : 'info'">{{
            job.enabled ? "开启" : "暂停"
          }}</ElTag>
        </button>
      </div>
    </aside>
    <main v-if="detailOpen" class="schedule-detail">
      <div class="manage-toolbar">
        <span>{{ detailStatusLabel }}</span
        ><template v-if="selectedJob"
          ><ElButton :disabled="Boolean(activeActionId)" @click="runNow(selectedJob)"
            >立即运行</ElButton
          ><ElButton :disabled="Boolean(activeActionId)" @click="toggle(selectedJob)">{{
            selectedJob.enabled ? "暂停" : "恢复"
          }}</ElButton
          ><ElButton type="danger" :disabled="Boolean(activeActionId)" @click="remove(selectedJob)"
            >删除</ElButton
          ></template
        ><ElButton @click="closeDetail">关闭</ElButton>
      </div>
      <ScheduledAgentEditor
        :job="selectedJob"
        :agents="availableAgents"
        :saving="saving"
        :save-state="saveState"
        :error="editorError"
        @change="queueAutoSave"
      />
      <section v-if="selectedJob">
        <h3>运行历史记录</h3>
        <ElEmpty
          v-if="!selectedJob.runs?.length"
          description="任务运行后，记录会显示在这里"
        /><button
          v-for="run in selectedJob.runs"
          :key="run.id"
          class="task-row"
          :disabled="!canOpenConversation(run)"
          :aria-label="runRecordLabel(run)"
          @click="openConversation(run)"
        >
          <ElTag
            :type="
              { success: 'success', danger: 'danger', warning: 'warning', active: 'primary' }[
                runStatusTone(run)
              ]
            "
            >{{ runStatusLabel(run) }}</ElTag
          ><span>{{ run.trigger === "manual" ? "手动运行" : "定时运行" }}</span
          ><small>{{ formatRunTime(run.scheduled_for) }}</small
          ><span>{{
            run.error_message || (canOpenConversation(run) ? "查看对话和运行结果" : "无对话")
          }}</span>
        </button>
      </section>
    </main>
  </section>
</template>
