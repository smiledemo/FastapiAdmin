<template>
  <section class="decisions" v-loading="loading">
    <div class="actions">
      <ElButton v-if="page?.can_create" type="primary" @click="create = true"
        >拆分并派发任务</ElButton
      >
      <ElSelect
        v-model="filter"
        placeholder="全部状态"
        aria-label="任务状态"
        clearable
        @change="load(0)"
      >
        <ElOption v-for="(label, key) in taskStates" :key="key" :value="key" :label="label" />
        <ElOption label="逾期" value="overdue" />
      </ElSelect>
      <ElCheckbox v-model="mine" @change="load(0)">仅与我相关</ElCheckbox>
      <ElButton @click="load(0)">刷新任务</ElButton>
    </div>
    <p v-if="failed" role="alert">任务列表暂不可用。</p>
    <p v-else-if="page && !page.items.length">当前没有可查看的任务。</p>
    <ul v-else-if="page">
      <li v-for="row in page.items" :key="row.id" class="row">
        <ElButton link type="primary" @click="openTask(row.id)">{{ row.title }}</ElButton>
        <ElTag>{{ taskStates[row.status] }}</ElTag>
        <ElTag v-if="row.overdue" type="danger">逾期</ElTag>
        <span>{{ row.due_on }} 截止</span>
      </li>
    </ul>
    <div v-if="offset || page?.has_more">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!page?.has_more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>

  <ElDialog
    v-model="create"
    title="派发决议任务"
    append-to-body
    width="min(94vw, 700px)"
    destroy-on-close
  >
    <DecisionForm v-if="create" :meeting-id="meetingId" @saved="created" />
  </ElDialog>
  <ElDialog
    v-model="taskOpen"
    title="决议任务详情"
    append-to-body
    width="min(94vw, 760px)"
    destroy-on-close
  >
    <section v-loading="taskLoading" class="decisions">
      <p v-if="taskFailed" role="alert">
        任务详情暂不可用。<ElButton link @click="loadTask(0)">重试</ElButton>
      </p>
      <template v-if="task">
        <h3>{{ task.title }}</h3>
        <p>{{ task.instruction }}</p>
        <p>责任人 {{ task.assignee_name || "—" }} · 复核人 {{ task.reviewer_name || "—" }}</p>
        <div class="actions">
          <ElTag>{{ taskStates[task.status] }}</ElTag
          ><ElTag v-if="task.overdue" type="danger">逾期</ElTag>
          <span>{{ task.due_on }} 截止</span>
        </div>
        <details>
          <summary>纪要第 {{ task.source.minutes_number }} 版 · 原始决定</summary>
          <p>{{ task.source.decision }}</p>
          <ElButton
            v-if="task.source.segment"
            link
            type="primary"
            @click="segment = task.source.segment"
            >定位来源片段</ElButton
          >
        </details>
        <div class="actions">
          <ElButton
            v-for="action in task.actions"
            :key="action"
            :disabled="working"
            @click="editAction(action)"
          >
            {{ taskActions[action] }}
          </ElButton>
          <ElButton v-if="task.can_reassign" :disabled="working" @click="assignOpen = true"
            >改派或调整期限</ElButton
          >
        </div>
        <h4>办理记录</h4>
        <ul>
          <li v-for="event in task.history" :key="event.id">
            <strong>{{ taskActions[event.action] || event.action }}</strong>
            · {{ new Date(event.created_at).toLocaleString() }}
            <p>{{ event.note }}</p>
            <MeetingReferences
              v-if="event.proof"
              :items="[event.proof]"
              @open="emit('archive', $event)"
            />
          </li>
        </ul>
        <div v-if="eventOffset || task.has_more">
          <ElButton :disabled="!eventOffset || taskLoading" @click="loadTask(eventOffset - 50)"
            >上一页</ElButton
          >
          <ElButton :disabled="!task.has_more || taskLoading" @click="loadTask(eventOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </template>
    </section>
  </ElDialog>
  <ElDialog
    v-model="actionOpen"
    :title="taskActions[currentAction]"
    append-to-body
    width="min(94vw, 620px)"
    destroy-on-close
  >
    <ElForm label-position="top" :disabled="working" @submit.prevent="applyAction">
      <ElFormItem :label="currentAction === 'submit' ? '办理结果' : '办理说明'">
        <ElInput v-model="note" maxlength="2000" type="textarea" :rows="4" />
      </ElFormItem>
      <template v-if="currentAction === 'submit'">
        <ElFormItem label="成果档案（选填）">
          <ElButton @click="picker = true">选取档案</ElButton>
          <ElButton v-if="proof" link @click="proof = undefined">清除</ElButton>
          <p v-if="proof">{{ proof.title }} · 第 {{ proof.version_no }} 版</p>
        </ElFormItem>
        <ElFormItem v-if="proof" label="佐证说明"
          ><ElInput v-model="proofReason" maxlength="250"
        /></ElFormItem>
      </template>
      <ElButton
        type="primary"
        native-type="submit"
        :loading="working"
        :disabled="!note.trim() || (!!proof && !proofReason.trim())"
      >
        {{ taskActions[currentAction] }}
      </ElButton>
    </ElForm>
    <EvidencePicker v-model="picker" @select="(value) => (proof = value)" />
  </ElDialog>
  <ElDialog
    v-model="assignOpen"
    title="改派或调整期限"
    append-to-body
    width="min(94vw, 650px)"
    destroy-on-close
  >
    <DecisionForm
      v-if="assignOpen && task"
      :meeting-id="meetingId"
      :task="task"
      @saved="reassigned"
    />
  </ElDialog>
  <ElDialog
    :model-value="!!segment"
    title="决议来源片段"
    append-to-body
    width="min(94vw, 850px)"
    destroy-on-close
    @close="segment = null"
  >
    <MeetingTranscript
      v-if="segment"
      :path="`/meetings/${meetingId}/recordings/${segment.recording_id}`"
      title="决议来源"
      :available="false"
      :initial-version-id="segment.transcript_id"
      :initial-time="segment.start_ms"
      :initial-index="segment.index"
      read-only
    />
  </ElDialog>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import EvidencePicker from "../archive/evidence-picker.vue";
import { api } from "../archive/intake";
import type { EvidenceSource } from "../archive/search-types";
import DecisionForm from "./decision-form.vue";
import MeetingReferences from "./references.vue";
import MeetingTranscript from "./transcript.vue";
import { taskActions, taskStates, type Task, type TaskDetail } from "./decision-types";

const props = defineProps<{ meetingId: number; initialTaskId?: number }>();
const emit = defineEmits<{ archive: [number] }>();
const path = "/meetings/" + props.meetingId + "/decisions";
const page = ref<{ items: Task[]; has_more: boolean; can_create: boolean }>();
const offset = ref(0);
const filter = ref("");
const mine = ref(false);
const loading = ref(false);
const failed = ref(false);
const create = ref(false);
const taskOpen = ref(false);
const taskId = ref<number>();
const task = ref<TaskDetail>();
const taskLoading = ref(false);
const taskFailed = ref(false);
const eventOffset = ref(0);
const actionOpen = ref(false);
const assignOpen = ref(false);
const currentAction = ref("");
const note = ref("");
const working = ref(false);
const picker = ref(false);
const proof = ref<EvidenceSource>();
const proofReason = ref("");
const segment = ref<TaskDetail["source"]["segment"]>(null);
let listRequest = 0;
let taskRequest = 0;
async function load(start: number) {
  const request = ++listRequest;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<typeof page.value>(path, {
      params: { offset: start, status: filter.value || undefined, mine: mine.value },
    });
    if (request !== listRequest) return;
    page.value = result;
    offset.value = start;
  } catch {
    if (request === listRequest) failed.value = true;
  } finally {
    if (request === listRequest) loading.value = false;
  }
}
async function loadTask(start: number) {
  if (!taskId.value) return;
  const request = ++taskRequest;
  taskLoading.value = true;
  taskFailed.value = false;
  try {
    const result = await api<TaskDetail>(path + "/" + taskId.value, { params: { offset: start } });
    if (request !== taskRequest) return;
    task.value = result;
    eventOffset.value = start;
  } catch {
    if (request === taskRequest) {
      task.value = undefined;
      taskFailed.value = true;
    }
  } finally {
    if (request === taskRequest) taskLoading.value = false;
  }
}
function openTask(id: number) {
  taskId.value = id;
  task.value = undefined;
  taskOpen.value = true;
  void loadTask(0);
}
function created(id: number) {
  create.value = false;
  void load(0);
  openTask(id);
}
function editAction(value: string) {
  currentAction.value = value;
  note.value = "";
  proof.value = undefined;
  proofReason.value = "";
  actionOpen.value = true;
}
async function applyAction() {
  if (!task.value || working.value || !note.value.trim()) return;
  const data = {
    action: currentAction.value,
    note: note.value.trim(),
    revision: task.value.revision,
    evidence: proof.value
      ? {
          source_version_id: proof.value.version_id,
          chunk_key: proof.value.chunk_key,
          reason: proofReason.value,
        }
      : null,
  };
  working.value = true;
  try {
    await api(path + "/" + task.value.id + "/actions", { method: "post", data });
    actionOpen.value = false;
    void load(offset.value);
  } catch {
    // Update the revision while preserving the entered result.
  } finally {
    await loadTask(0);
    working.value = false;
  }
}
function reassigned() {
  assignOpen.value = false;
  void Promise.all([load(offset.value), loadTask(0)]);
}
onMounted(() => {
  void load(0);
  if (props.initialTaskId) openTask(props.initialTaskId);
});
</script>

<style scoped>
.decisions {
  display: grid;
  gap: 0.65rem;
  overflow-wrap: anywhere;
}
.decisions h3,
.decisions h4,
.decisions p,
.decisions ul {
  margin: 0;
}
.decisions ul {
  list-style: none;
  padding: 0;
}
.decisions li {
  padding: 0.55rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
}
.actions,
.row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
.actions :deep(.el-select) {
  width: 9rem;
}
.row :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
}
</style>
