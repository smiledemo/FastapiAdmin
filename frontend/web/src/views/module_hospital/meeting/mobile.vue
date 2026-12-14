<template>
  <section class="mobile" v-loading="loading">
    <div class="toolbar">
      <ElButton :disabled="busy" @click="load(offset)">刷新</ElButton>
      <ElButton v-if="canScan" @click="emit('scan')">手机扫描</ElButton>
    </div>
    <ElTabs v-model="section" @tab-change="load(0)">
      <ElTabPane label="现场待办" name="meetings" />
      <ElTabPane label="决议待办" name="decisions" />
      <ElTabPane label="临时调度" name="dispatch" />
      <ElTabPane label="离线材料" name="packets" />
    </ElTabs>
    <p v-if="failed" role="alert">加载失败，请刷新重试。</p>
    <p v-else-if="empty && !loading">暂无记录。</p>

    <ul v-if="section === 'meetings'" class="cards">
      <li v-for="row in meetings" :key="row.id">
        <strong>{{ row.title }}</strong>
        <p>{{ dateTime(row.starts_at) }} · {{ row.location }}</p>
        <div class="toolbar">
          <ElButton v-if="row.can_check_in" type="primary" :disabled="busy" @click="checkIn(row)">
            确认会议到场
          </ElButton>
          <ElTag v-else-if="row.attendance.status === 'present'" type="success">已签到</ElTag>
          <ElButton :disabled="busy" @click="openAssignments(row.id)">我的现场任务</ElButton>
        </div>
      </li>
    </ul>

    <ul v-if="section === 'decisions'" class="cards">
      <li v-for="row in decisions" :key="row.id">
        <strong>{{ row.title }}</strong>
        <p>
          {{ row.meeting_title }} · {{ row.reviewing ? "待复核" : "待办理" }} · {{ row.due_on }}
        </p>
        <ElButton type="primary" plain @click="openDecision(row)">打开任务</ElButton>
      </li>
    </ul>

    <ul v-if="section === 'dispatch'" class="cards">
      <li v-for="row in dispatch" :key="row.id">
        <strong>{{ row.title || "当前不可访问的调度通知" }}</strong>
        <p v-if="row.number">第 {{ row.number }} 版 · {{ dispatchLabel(row) }}</p>
        <p v-if="row.escalated_at">已升级 {{ dateTime(row.escalated_at) }}</p>
        <p v-else-if="row.reminded_at">已催办 {{ dateTime(row.reminded_at) }}</p>
        <div class="toolbar" v-if="row.meeting_id">
          <ElButton :disabled="busy" @click="openAssignments(row.meeting_id, row)"
            >查看当前日程</ElButton
          >
          <ElButton
            v-if="row.needs_reply"
            type="primary"
            :disabled="busy"
            @click="reply(row, 'confirmed')"
          >
            确认安排
          </ElButton>
          <ElButton v-if="row.needs_reply" :disabled="busy" @click="reply(row, 'unavailable')">
            无法执行
          </ElButton>
        </div>
      </li>
    </ul>

    <template v-if="section === 'packets'">
      <p><a :href="offlineReader" download="医院离线材料打开工具.html">下载离线打开工具</a></p>
      <ul class="cards">
        <li v-for="row in packets" :key="row.id">
          <strong>{{ row.title || "受控材料包" }} · #{{ row.id }}</strong>
          <p>领取有效期至 {{ dateTime(row.expires_at) }}</p>
          <p v-if="row.cleaned_at">已确认清理 {{ dateTime(row.cleaned_at) }}</p>
          <p v-else-if="row.revoked_at">已撤回</p>
          <p v-else-if="row.claim_count">
            已领取 {{ row.claim_count }} 次，请在使用结束后清理副本。
          </p>
          <div class="toolbar">
            <ElButton
              v-if="row.can_claim"
              type="primary"
              :disabled="busy || !!keyForCopy"
              @click="claim(row)"
            >
              领取加密材料包
            </ElButton>
            <ElButton
              v-if="row.claim_count && !row.cleaned_at"
              :disabled="busy"
              @click="cleanup(row)"
            >
              确认已清理全部副本
            </ElButton>
          </div>
        </li>
      </ul>
    </template>

    <div v-if="offset || more" class="toolbar">
      <ElButton :disabled="!offset || loading || busy" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more || loading || busy" @click="load(offset + 50)">下一页</ElButton>
    </div>

    <ElDialog
      v-model="assignmentsOpen"
      title="我的现场任务"
      width="min(94vw, 640px)"
      append-to-body
      destroy-on-close
    >
      <p v-if="assignmentsFailed" role="alert">日程加载失败，请关闭后重试。</p>
      <p v-else-if="!assignments.length && !assignmentsLoading">当前没有安排给您的任务。</p>
      <ul class="cards" v-loading="assignmentsLoading">
        <li v-for="row in assignments" :key="row.key">
          <strong>{{ row.title }}</strong>
          <p>第 {{ row.version }} 版 · {{ dateTime(row.start) }} · {{ row.minutes }} 分钟</p>
          <p v-if="row.mode === 'remote'">远程参与</p>
          <p v-else>{{ [row.campus, row.site].filter(Boolean).join(" · ") || "到场" }}</p>
          <p v-if="row.arrived_at">已确认到场 {{ dateTime(row.arrived_at) }}</p>
          <ElButton v-else-if="row.can_arrive" type="primary" :disabled="busy" @click="arrive(row)">
            确认任务到场
          </ElButton>
          <p v-else-if="row.mode === 'onsite'">任务开始前 30 分钟至结束前可确认到场。</p>
        </li>
      </ul>
    </ElDialog>
    <ElDialog
      v-model="decisionOpen"
      title="决议待办"
      width="min(94vw, 840px)"
      append-to-body
      destroy-on-close
      @closed="load(offset)"
    >
      <MeetingDecisions
        v-if="decisionOpen && decision"
        :meeting-id="decision.meeting_id"
        :initial-task-id="decision.id"
        @archive="emit('archive', $event)"
      />
    </ElDialog>
    <ElDialog
      :model-value="!!keyForCopy"
      title="保存本次解密口令"
      width="min(94vw, 540px)"
      append-to-body
      :show-close="false"
      :close-on-click-modal="false"
      :close-on-press-escape="false"
    >
      <p>把口令和材料包分开保管。使用下载的离线打开工具，选择材料包并输入口令。</p>
      <ElInput :model-value="keyForCopy" readonly aria-label="本次解密口令" />
      <template #footer>
        <ElButton type="primary" @click="keyForCopy = ''">已单独保存口令</ElButton>
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { request } from "@utils";
import { api } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import MeetingDecisions from "./decisions.vue";
import { dispatchLabel, type Dispatch, type Packet, type Page } from "./field-types";
import type { Member } from "./types";

type Meeting = {
  id: number;
  title: string;
  starts_at: string;
  location: string;
  attendance: Member;
  can_check_in: boolean;
};
type Decision = {
  id: number;
  title: string;
  due_on: string;
  meeting_id: number;
  meeting_title: string;
  reviewing: boolean;
};
type Assignment = {
  version: number;
  key: string;
  title: string;
  start: string;
  minutes: number;
  site: string | null;
  campus: string | null;
  mode: "onsite" | "remote";
  arrived_at: string | null;
  can_arrive: boolean;
};
type Section = "meetings" | "decisions" | "dispatch" | "packets";

withDefaults(defineProps<{ canScan?: boolean }>(), { canScan: true });
const emit = defineEmits<{ scan: []; archive: [number] }>();
const offlineReader = import.meta.env.BASE_URL + "hospital-offline-reader.html";
const base = "/meetings/field/mobile";
const dispatchPath = "/meetings/schedule-notices";
const section = ref<Section>("meetings");
const meetings = ref<Meeting[]>([]);
const decisions = ref<Decision[]>([]);
const dispatch = ref<Dispatch[]>([]);
const packets = ref<Packet[]>([]);
const lists = { meetings, decisions, dispatch, packets };
const empty = computed(() => !lists[section.value].value.length);
const loading = ref(false);
const failed = ref(false);
const busy = ref(false);
const more = ref(false);
const offset = ref(0);
const assignmentsOpen = ref(false);
const assignmentsLoading = ref(false);
const assignmentsFailed = ref(false);
const assignments = ref<Assignment[]>([]);
const assignmentMeeting = ref<number>();
const decisionOpen = ref(false);
const decision = ref<Decision>();
const keyForCopy = ref("");
let sequence = 0;

function dateTime(value: string) {
  return new Date(value).toLocaleString();
}

async function load(start: number) {
  const current = ++sequence;
  const name = section.value;
  loading.value = true;
  failed.value = false;
  offset.value = start;
  more.value = false;
  const params = { offset: start };
  try {
    const setPage = <T,>(page: Page<T>, target: { value: T[] }) => {
      if (current !== sequence) return;
      target.value = page.items;
      more.value = page.has_more;
    };
    switch (name) {
      case "meetings":
        setPage(await api<Page<Meeting>>(base + "/meetings", { params }), meetings);
        break;
      case "decisions":
        setPage(await api<Page<Decision>>(base + "/decisions", { params }), decisions);
        break;
      case "dispatch":
        setPage(await api<Page<Dispatch>>(dispatchPath + "/inbox", { params }), dispatch);
        break;
      case "packets":
        setPage(await api<Page<Packet>>(base + "/packets", { params }), packets);
        break;
    }
  } catch {
    if (current === sequence) {
      lists[name].value = [];
      failed.value = true;
    }
  } finally {
    if (current === sequence) loading.value = false;
  }
}

async function perform(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  try {
    await action();
  } catch {
    // The request client presents server errors.
  } finally {
    busy.value = false;
  }
}

function checkIn(row: Meeting) {
  return perform(async () => {
    await api("/meetings/" + row.id + "/check-in", { method: "post" });
    await load(offset.value);
  });
}

async function openAssignments(id: number, notice?: Dispatch) {
  assignmentMeeting.value = id;
  assignments.value = [];
  assignmentsOpen.value = true;
  assignmentsLoading.value = true;
  assignmentsFailed.value = false;
  try {
    assignments.value = await api<Assignment[]>("/meetings/" + id + "/field-assignments");
    if (notice && (notice.unread ?? !notice.read_at)) {
      await api(dispatchPath + "/" + notice.id + "/read", { method: "post" });
      await load(offset.value);
    }
  } catch {
    assignmentsFailed.value = true;
  } finally {
    assignmentsLoading.value = false;
  }
}

function arrive(row: Assignment) {
  return perform(async () => {
    const result = await api<{ arrived_at: string }>(
      `/meetings/${assignmentMeeting.value}/field-assignments/${row.version}/${row.key}/arrive`,
      { method: "post" }
    );
    row.arrived_at = result.arrived_at;
    row.can_arrive = false;
  });
}

function openDecision(row: Decision) {
  decision.value = row;
  decisionOpen.value = true;
}

function reply(row: Dispatch, response: "confirmed" | "unavailable") {
  return perform(async () => {
    const note =
      response === "confirmed" ? "" : await actionReason("无法执行", "填写无法执行的原因", 250);
    if (note === undefined) return;
    await api(dispatchPath + "/" + row.id + "/reply", { method: "post", data: { response, note } });
    await load(offset.value);
  });
}

function claim(row: Packet) {
  return perform(async () => {
    if (!crypto.subtle) {
      ElMessage.error("请在 HTTPS 页面使用支持 Web Crypto 的浏览器领取材料");
      return;
    }
    const key = Array.from(crypto.getRandomValues(new Uint8Array(32)), (n) =>
      n.toString(16).padStart(2, "0")
    ).join("");
    const { data } = await request<Blob>({
      url: "/hospital" + base + "/packets/" + row.id + "/claim",
      method: "post",
      data: { key },
      responseType: "blob",
      timeout: 120_000,
    });
    if (data.type !== "application/octet-stream") {
      ElMessage.error("领取响应格式有误，请重试");
      return;
    }
    const href = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = href;
    link.download = "hospital-packet-" + row.id + ".hmp";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 30_000);
    keyForCopy.value = key;
    await load(offset.value);
  });
}

function cleanup(row: Packet) {
  return perform(async () => {
    const accepted = await ElMessageBox.confirm(
      "请先删除加密包、解压文件及解密口令。确认后将停止对此包的领取。",
      "确认已清理"
    )
      .then(() => true)
      .catch(() => false);
    if (!accepted) return;
    await api(base + "/packets/" + row.id + "/cleanup", { method: "post" });
    await load(offset.value);
  });
}

onMounted(() => void load(0));
</script>

<style scoped>
.mobile,
.cards {
  display: grid;
  gap: 0.65rem;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.toolbar :deep(.el-button) {
  margin: 0;
}
.cards {
  list-style: none;
  padding: 0;
  margin: 0;
}
.cards li {
  border: 1px solid var(--el-border-color);
  border-radius: 0.5rem;
  padding: 0.9rem;
  overflow-wrap: anywhere;
}
.cards p {
  margin: 0.4rem 0;
}
</style>
