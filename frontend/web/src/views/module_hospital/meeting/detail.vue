<template>
  <section v-loading="loading" class="meeting-detail">
    <p v-if="failed" role="alert">会议加载失败。<ElButton link @click="load">重试</ElButton></p>
    <template v-if="detail">
      <header>
        <h3>{{ detail.title }}</h3>
        <div class="actions">
          <ElTag>{{ states[detail.status] }}</ElTag>
          <span>{{ detail.location }}</span>
        </div>
        <p>{{ dateTime(detail.starts_at) }} 至 {{ dateTime(detail.ends_at) }}</p>
        <p v-if="detail.project">
          <ElButton
            v-if="links"
            link
            type="primary"
            @click="
              links.assessment({
                businessType: detail.project.business_type,
                projectId: detail.project.id,
              })
            "
          >
            {{ detail.project.title }}
          </ElButton>
          <template v-else>{{ detail.project.title }}</template>
        </p>
        <p v-if="detail.can_manage">会议资源 #{{ detail.resource_id }}</p>
        <p v-if="detail.opened_at">
          实际开始 {{ dateTime(detail.opened_at) }}
          <span v-if="detail.ended_at"> · 结束 {{ dateTime(detail.ended_at) }}</span>
        </p>
      </header>
      <div class="actions">
        <ElButton @click="scheduleOpen = true">现场排程</ElButton>
        <ElButton v-if="detail.can_manage && detail.project" @click="packetsOpen = true"
          >离线材料包</ElButton
        >
        <ElButton v-if="detail.status === 'completed'" @click="decisionsOpen = true"
          >决议任务</ElButton
        >
        <ElButton
          v-if="['in_progress', 'completed'].includes(detail.status)"
          @click="minutesOpen = true"
          >会议纪要</ElButton
        >
        <ElButton
          v-if="detail.can_access_recordings"
          :disabled="busy"
          @click="recordingsOpen = true"
          >会议录音与转写</ElButton
        >
        <ElButton v-if="detail.can_plan" :disabled="busy" @click="planOpen = true"
          >编辑计划</ElButton
        >
        <ElButton v-if="detail.can_plan" :disabled="busy" @click="rosterOpen = true"
          >编辑参会名单</ElButton
        >
        <ElButton v-if="detail.can_check_in" type="primary" :disabled="busy" @click="checkIn"
          >本人签到</ElButton
        >
        <ElButton
          v-for="action in detail.actions"
          :key="action"
          :disabled="busy"
          @click="transition(action)"
        >
          {{ transitions[action] }}
        </ElButton>
      </div>
      <section class="section">
        <h4>会议议程</h4>
        <p v-if="!detail.agenda.length">待添加议程。</p>
        <ol v-else>
          <li v-for="(item, index) in detail.agenda" :key="index">
            {{ item.title }} · {{ item.minutes }} 分钟
            <span v-if="item.presenter_id"> · {{ presenter(item.presenter_id) }}</span>
          </li>
        </ol>
      </section>
      <section class="section">
        <h4>参会与签到</h4>
        <p v-if="!detail.participants.length">待添加参会人。</p>
        <ul v-else class="entries">
          <li v-for="person in detail.participants" :key="person.user_id">
            <div class="actions">
              <strong>{{ person.name }}</strong>
              <span>{{ roles[person.role] }} · {{ person.required ? "须参加" : "选参加" }}</span>
              <ElTag v-if="person.status" size="small">{{ attendanceStates[person.status] }}</ElTag>
              <span v-if="person.checked_at">{{ dateTime(person.checked_at) }}</span>
              <ElButton
                v-if="detail.can_manage && ['in_progress', 'completed'].includes(detail.status)"
                link
                type="primary"
                :disabled="busy"
                @click="editAttendance(person)"
                >登记或更正</ElButton
              >
            </div>
            <p v-if="person.reason">{{ person.reason }}</p>
          </li>
        </ul>
      </section>
      <section class="section" v-loading="attachmentsLoading">
        <div class="actions">
          <h4>会议附件</h4>
          <ElButton v-if="detail.can_attach" :disabled="busy" @click="addAttachment"
            >关联档案附件</ElButton
          >
        </div>
        <p v-if="attachmentsFailed" role="alert">
          附件加载失败。<ElButton link @click="loadAttachments(attachmentOffset)">重试</ElButton>
        </p>
        <p v-else-if="!attachments.length">暂无附件。</p>
        <MeetingReferences :items="attachments" @open="openSource" />
        <div v-if="attachmentOffset || attachmentMore" class="actions">
          <ElButton
            :disabled="!attachmentOffset || attachmentsLoading"
            @click="loadAttachments(attachmentOffset - 50)"
            >上一页</ElButton
          >
          <ElButton
            :disabled="!attachmentMore || attachmentsLoading"
            @click="loadAttachments(attachmentOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </section>
      <section class="section" v-loading="recordsLoading">
        <div class="actions">
          <h4>现场记录</h4>
          <ElButton v-if="detail.can_record" :disabled="busy" @click="recordOpen = true"
            >新增现场记录</ElButton
          >
        </div>
        <p v-if="recordsFailed" role="alert">
          现场记录加载失败。<ElButton link @click="loadRecords(recordOffset)">重试</ElButton>
        </p>
        <p v-else-if="!records.length">暂无现场记录。</p>
        <ul v-else class="entries">
          <li v-for="record in records" :key="record.id">
            <strong>{{ recordKinds[record.kind] }}</strong> · {{ record.location }} ·
            {{ dateTime(record.created_at) }}
            <p class="body">{{ record.content }}</p>
            <p v-if="record.link">
              第 {{ record.link.round_number }} 轮 · {{ record.link.code }} {{ record.link.title }}
              <span v-if="record.link.issue_id"> · 整改 #{{ record.link.issue_id }}</span>
              <ElButton
                v-if="links && detail.project"
                link
                type="primary"
                @click="
                  links.assessment({
                    businessType: detail.project.business_type,
                    projectId: detail.project.id,
                    roundId: record.link.round_id,
                    nodeId: record.link.node_id,
                  })
                "
              >
                打开关联条目
              </ElButton>
            </p>
            <MeetingReferences :items="record.attachments" @open="openSource" />
          </li>
        </ul>
        <div v-if="recordOffset || recordMore" class="actions">
          <ElButton
            :disabled="!recordOffset || recordsLoading"
            @click="loadRecords(recordOffset - 50)"
            >上一页</ElButton
          >
          <ElButton
            :disabled="!recordMore || recordsLoading"
            @click="loadRecords(recordOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </section>
    </template>

    <ElDialog
      v-model="scheduleOpen"
      title="现场排程"
      append-to-body
      width="min(94vw, 1020px)"
      destroy-on-close
    >
      <MeetingSchedule v-if="scheduleOpen && detail" :meeting-id="detail.id" />
    </ElDialog>
    <ElDialog
      v-model="packetsOpen"
      title="离线材料包"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <FieldPackets v-if="packetsOpen && detail" :meeting-id="detail.id" />
    </ElDialog>
    <ElDialog
      v-model="decisionsOpen"
      title="决议任务"
      append-to-body
      width="min(94vw, 850px)"
      destroy-on-close
    >
      <MeetingDecisions
        v-if="decisionsOpen && detail"
        :meeting-id="detail.id"
        :initial-task-id="decisionTarget"
        @archive="emit('archive', $event)"
      />
    </ElDialog>
    <ElDialog
      v-model="minutesOpen"
      title="会议纪要"
      append-to-body
      width="min(94vw, 850px)"
      destroy-on-close
    >
      <MeetingMinutes
        v-if="minutesOpen && detail"
        :meeting-id="detail.id"
        :meeting-title="detail.title"
        @archive="emit('archive', $event)"
      />
    </ElDialog>
    <ElDialog
      v-model="recordingsOpen"
      title="会议录音与转写"
      append-to-body
      width="min(94vw, 850px)"
      destroy-on-close
    >
      <MeetingRecordings
        v-if="recordingsOpen && detail"
        :meeting-id="detail.id"
        :records="records"
      />
    </ElDialog>
    <ElDialog
      v-model="planOpen"
      title="编辑会议计划"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <MeetingPlan v-if="planOpen && detail" :detail="detail" @saved="planSaved" />
    </ElDialog>
    <ElDialog
      v-model="rosterOpen"
      title="参会名单"
      append-to-body
      width="min(94vw, 680px)"
      destroy-on-close
    >
      <MeetingRoster v-if="rosterOpen && detail" :detail="detail" @saved="rosterSaved" />
    </ElDialog>
    <ElDialog
      v-model="recordOpen"
      title="新增现场记录"
      append-to-body
      width="min(94vw, 720px)"
      destroy-on-close
    >
      <MeetingFieldRecord v-if="recordOpen && detail" :detail="detail" @saved="recordSaved" />
    </ElDialog>
    <ElDialog
      v-model="attendanceOpen"
      title="登记或更正签到"
      append-to-body
      width="min(94vw, 560px)"
      destroy-on-close
    >
      <ElForm v-if="member" :disabled="busy" label-position="top" @submit.prevent="saveAttendance">
        <p>{{ member.name }}</p>
        <ElFormItem label="签到状态">
          <ElSelect v-model="selectedStatus">
            <ElOption
              v-for="(label, value) in attendanceStates"
              :key="value"
              :value="value"
              :label="label"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="登记或更正原因"
          ><ElInput v-model="attendanceReason" maxlength="250" type="textarea"
        /></ElFormItem>
        <ElButton
          type="primary"
          native-type="submit"
          :loading="busy"
          :disabled="!attendanceReason.trim() || selectedStatus === member.status"
          >保存签到状态</ElButton
        >
      </ElForm>
    </ElDialog>
    <EvidencePicker v-model="pickerOpen" @select="chooseSource" />
    <ElDialog
      v-model="attachmentOpen"
      title="关联会议附件"
      append-to-body
      width="min(94vw, 620px)"
      destroy-on-close
    >
      <ElForm
        v-if="candidate"
        label-position="top"
        :disabled="busy"
        @submit.prevent="saveAttachment"
      >
        <p>{{ candidate.title }} · 第 {{ candidate.version_no }} 版 {{ candidate.page_label }}</p>
        <ElFormItem label="附件说明"
          ><ElInput v-model="attachmentReason" maxlength="250" type="textarea"
        /></ElFormItem>
        <ElButton
          type="primary"
          native-type="submit"
          :loading="busy"
          :disabled="!attachmentReason.trim()"
          >保存附件</ElButton
        >
      </ElForm>
    </ElDialog>
    <ElDialog
      v-model="sourceOpen"
      title="附件档案调阅"
      append-to-body
      width="min(94vw, 850px)"
      destroy-on-close
    >
      <ArchiveDelivery
        v-if="sourceOpen && source"
        :resource-id="source.resource_id"
        :can-preview="source.can_preview"
        :can-download="source.can_download"
      />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { inject, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import ArchiveDelivery from "../archive/delivery.vue";
import { portalLinks } from "../portal-links";
import EvidencePicker from "../archive/evidence-picker.vue";
import { api, newKey } from "../archive/intake";
import type { EvidenceSource } from "../archive/search-types";
import { actionReason } from "../assessment/review-ui";
import type { Page } from "../assessment/types";
import MeetingFieldRecord from "./field-record.vue";
import MeetingMinutes from "./minutes.vue";
import MeetingDecisions from "./decisions.vue";
import MeetingSchedule from "./schedule.vue";
import FieldPackets from "./field-packets.vue";
import MeetingPlan from "./plan.vue";
import MeetingReferences from "./references.vue";
import MeetingRecordings from "./recordings.vue";
import MeetingRoster from "./roster.vue";
import {
  attendanceStates,
  recordKinds,
  roles,
  states,
  transitions,
  type Attachment,
  type AttendanceState,
  type Detail,
  type FieldRecord,
  type Member,
  type Transition,
} from "./types";

const props = defineProps<{ id: number; decisionTarget?: number; scheduleTarget?: boolean }>();
const emit = defineEmits<{ changed: []; archive: [number] }>();
const links = inject(portalLinks);
const path = "/meetings/" + props.id;
const detail = ref<Detail>();
const loading = ref(false);
const failed = ref(false);
const busy = ref(false);
const recordingsOpen = ref(false);
const minutesOpen = ref(false);
const decisionsOpen = ref(!!props.decisionTarget);
const scheduleOpen = ref(!!props.scheduleTarget);
const packetsOpen = ref(false);
const planOpen = ref(false);
const rosterOpen = ref(false);
const attendanceOpen = ref(false);
const recordOpen = ref(false);
const member = ref<Member>();
const selectedStatus = ref<AttendanceState>("pending");
const attendanceReason = ref("");
const pickerOpen = ref(false);
const attachmentOpen = ref(false);
const candidate = ref<EvidenceSource>();
const attachmentReason = ref("");
const attachments = ref<Attachment[]>([]);
const attachmentOffset = ref(0);
const attachmentMore = ref(false);
const attachmentsLoading = ref(false);
const attachmentsFailed = ref(false);
const records = ref<FieldRecord[]>([]);
const recordOffset = ref(0);
const recordMore = ref(false);
const recordsLoading = ref(false);
const recordsFailed = ref(false);
type Delivery = { resource_id: number; can_preview: boolean; can_download: boolean };
const source = ref<Delivery>();
const sourceOpen = ref(false);
let attachmentKey = newKey();
let attachmentBody = "";
function dateTime(value: string) {
  return new Date(value).toLocaleString();
}
function presenter(id: number) {
  return detail.value?.participants.find((row) => row.user_id === id)?.name || "参会人 #" + id;
}
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    detail.value = await api<Detail>(path);
  } catch {
    detail.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function loadAttachments(offset: number) {
  if (attachmentsLoading.value) return;
  attachmentsLoading.value = true;
  attachmentsFailed.value = false;
  try {
    const rows = await api<Page<Attachment>>(path + "/attachments", { params: { offset } });
    attachments.value = rows.items;
    attachmentMore.value = rows.has_more;
    attachmentOffset.value = offset;
  } catch {
    attachments.value = [];
    attachmentsFailed.value = true;
  } finally {
    attachmentsLoading.value = false;
  }
}
async function loadRecords(offset: number) {
  if (recordsLoading.value) return;
  recordsLoading.value = true;
  recordsFailed.value = false;
  try {
    const rows = await api<Page<FieldRecord>>(path + "/records", { params: { offset } });
    records.value = rows.items;
    recordMore.value = rows.has_more;
    recordOffset.value = offset;
  } catch {
    records.value = [];
    recordsFailed.value = true;
  } finally {
    recordsLoading.value = false;
  }
}
async function transition(action: Transition) {
  if (busy.value || !detail.value) return;
  const revision = detail.value.revision;
  const reason = await actionReason(transitions[action], "填写办理说明", 250);
  if (!reason || busy.value) return;
  busy.value = true;
  try {
    await api(path + "/actions", { method: "post", data: { action, revision, reason } });
    emit("changed");
  } catch {
    // Refresh state when another organizer has acted.
  } finally {
    await load();
    busy.value = false;
  }
}
async function checkIn() {
  if (busy.value) return;
  busy.value = true;
  try {
    await api(path + "/check-in", { method: "post" });
    ElMessage.success("签到成功");
  } catch {
    // The current attendance state is refreshed below.
  } finally {
    await load();
    busy.value = false;
  }
}
function editAttendance(person: Member) {
  member.value = person;
  selectedStatus.value = person.status ?? "pending";
  attendanceReason.value = "";
  attendanceOpen.value = true;
}
async function saveAttendance() {
  const row = member.value;
  if (!row || row.revision == null || busy.value || !attendanceReason.value.trim()) return;
  busy.value = true;
  try {
    await api(path + "/attendance/" + row.user_id, {
      method: "put",
      data: {
        status: selectedStatus.value,
        reason: attendanceReason.value.trim(),
        revision: row.revision,
      },
    });
    attendanceOpen.value = false;
  } catch {
    // Preserve the reason while refreshing the current attendance revision.
  } finally {
    await load();
    member.value = detail.value?.participants.find((entry) => entry.user_id === row.user_id);
    busy.value = false;
  }
}
function planSaved() {
  planOpen.value = false;
  emit("changed");
  void load();
}
function rosterSaved() {
  rosterOpen.value = false;
  void load();
}
function recordSaved() {
  recordOpen.value = false;
  void loadRecords(0);
}
function addAttachment() {
  pickerOpen.value = true;
}
function chooseSource(picked: EvidenceSource) {
  candidate.value = picked;
  attachmentReason.value = "";
  attachmentKey = newKey();
  attachmentBody = "";
  attachmentOpen.value = true;
}
async function saveAttachment() {
  const picked = candidate.value;
  if (!picked || !attachmentReason.value.trim() || busy.value) return;
  const data = {
    source_version_id: picked.version_id,
    chunk_key: picked.chunk_key,
    reason: attachmentReason.value.trim(),
  };
  const fingerprint = JSON.stringify(data);
  if (attachmentBody && fingerprint !== attachmentBody) attachmentKey = newKey();
  attachmentBody = fingerprint;
  busy.value = true;
  try {
    await api(path + "/attachments", {
      method: "post",
      data,
      headers: { "Idempotency-Key": attachmentKey },
    });
    attachmentOpen.value = false;
    await loadAttachments(0);
  } catch {
    // Preserve the reference and request key for retry.
  } finally {
    busy.value = false;
  }
}
async function openSource(id: number) {
  if (links) {
    emit("archive", id);
    return;
  }
  try {
    source.value = await api<Delivery>("/archive-versions/" + id);
    sourceOpen.value = true;
  } catch {
    source.value = undefined;
  }
}
onMounted(() => {
  void Promise.all([load(), loadAttachments(0), loadRecords(0)]);
});
</script>

<style scoped>
.meeting-detail,
.section {
  display: grid;
  gap: 0.65rem;
  overflow-wrap: anywhere;
}
.meeting-detail {
  gap: 1rem;
}
header {
  display: grid;
  gap: 0.45rem;
}
h3,
h4,
p,
ol,
ul {
  margin: 0;
}
ol {
  padding-left: 1.4rem;
}
.actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.actions :deep(.el-button) {
  margin: 0;
}
.entries {
  list-style: none;
  padding: 0;
}
.entries li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.55rem 0;
}
.body {
  white-space: pre-wrap;
  margin: 0.35rem 0;
}
</style>
