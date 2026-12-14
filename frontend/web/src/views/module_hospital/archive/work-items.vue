<template>
  <section v-loading="loading" class="work-items">
    <ElRadioGroup v-model="tab" @change="load(0)">
      <ElRadioButton value="inbox">任务</ElRadioButton>
      <ElRadioButton value="notices">站内消息</ElRadioButton>
    </ElRadioGroup>
    <div class="actions">
      <ElButton :loading="loading" @click="load(0)">刷新</ElButton>
      <template v-if="tab === 'inbox'">
        <ElSelect v-model="responsibility" aria-label="待办责任" class="filter" @change="load(0)">
          <ElOption label="待我审核或经办" value="assigned" />
          <ElOption label="我主责发起" value="submitted" />
          <ElOption label="我参与协同" value="collaborator" />
          <ElOption label="我担任替补" value="substitute" />
        </ElSelect>
        <ElSelect v-model="status" aria-label="待办状态" class="filter" @change="load(0)">
          <ElOption
            v-for="option in statusOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </ElSelect>
        <ElSelect v-model="kind" aria-label="任务类型" class="filter" @change="load(0)">
          <ElOption label="全部类型" value="all" />
          <ElOption
            v-for="(label, value) in kindLabels"
            :key="value"
            :label="label"
            :value="value"
          />
        </ElSelect>
      </template>
      <ElCheckbox v-if="tab === 'notices'" v-model="unread" @change="load(0)">仅未读</ElCheckbox>
    </div>
    <p v-if="failed" role="alert">加载失败，可刷新重试。</p>
    <template v-else-if="tab === 'inbox'">
      <p v-if="!approvals.length">没有符合条件的任务。</p>
      <ul v-else class="entries">
        <li v-for="entry in approvals" :key="entry.work_id">
          <div>
            <strong>{{ entry.title || "已作废版本 #" + entry.version_id }}</strong>
            <p>
              {{ taskLabel(entry) }} · {{ labels[entry.status]
              }}{{ entry.due_at || entry.due_on ? " · " + formatDeadline(entry) : "" }}
            </p>
            <p v-if="responsibility === 'substitute' && active(entry)">
              {{ entry.escalated_at ? "已启用替补" : "待启用替补" }}
            </p>
            <p v-if="entry.escalated_at">已于 {{ formatTime(entry.escalated_at) }} 升级</p>
          </div>
          <div class="actions">
            <ElButton
              v-if="
                entry.kind === 'archive_approval' && entry.is_assignee && entry.status === 'open'
              "
              link
              type="primary"
              :disabled="busy || loading"
              @click="act(entry, 'start')"
              >开始处理</ElButton
            >
            <ElButton
              v-if="
                entry.kind === 'archive_approval' && responsibility === 'submitted' && active(entry)
              "
              link
              :disabled="busy || loading || !!entry.reminded_at"
              @click="act(entry, 'remind')"
              >{{ entry.reminded_at ? "已催办" : "催办" }}</ElButton
            >
            <ElButton
              v-if="responsibility === 'collaborator' && entry.can_collaborate"
              link
              type="primary"
              :disabled="busy || loading"
              @click="act(entry, 'collaborate')"
              >协同确认</ElButton
            >
            <ElButton
              v-if="
                entry.kind === 'archive_approval' &&
                responsibility === 'submitted' &&
                active(entry) &&
                entry.substitute_id &&
                !entry.escalated_at
              "
              link
              :disabled="busy || loading"
              @click="escalate(entry)"
              >升级至替补</ElButton
            >
            <ElButton link type="primary" @click="openWork(entry)">打开任务</ElButton>
          </div>
        </li>
      </ul>
    </template>
    <template v-else>
      <p v-if="!notices.length">当前没有{{ unread ? "未读" : "" }}提醒。</p>
      <ul v-else class="entries">
        <li v-for="entry in notices" :key="entry.id">
          <div>
            <strong>{{ entry.message }}</strong>
            <p>{{ entry.title ? entry.title + " · " : "" }}{{ formatTime(entry.delivered_at) }}</p>
          </div>
          <div class="actions">
            <ElButton
              v-if="!entry.read_at"
              link
              :disabled="marking.has(entry.id)"
              @click="readNotice(entry)"
              >标为已读</ElButton
            >
            <ElButton
              v-if="entry.version_id"
              link
              type="primary"
              :disabled="busy || loading"
              @click="openNotice(entry)"
              >打开关联事项</ElButton
            >
          </div>
        </li>
      </ul>
    </template>
    <div class="actions">
      <ElButton v-if="offset > 0" :disabled="loading || busy" @click="load(offset - 50)"
        >上一页</ElButton
      >
      <ElButton v-if="hasMore" :disabled="loading || busy" @click="load(offset + 50)"
        >下一页</ElButton
      >
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessageBox } from "element-plus";
import { api } from "./intake";
import type { WorkKind, WorkTarget } from "./work-target";

type WorkState = "open" | "in_progress" | "completed" | "cancelled";
type InboxItem = {
  id: number;
  version_id: number;
  title: string | null;
  kind: WorkKind;
  work_id: string;
  due_at: string | null;
  due_on: string | null;
  business_type?: "loan" | "transfer" | "review";
  can_collaborate: boolean;
  is_assignee: boolean;
  substitute_id: number | null;
  escalated_at: string | null;
  revision: number;
  status: WorkState;
  reminded_at: string | null;
};
const kindLabels: Record<WorkKind, string> = {
  archive_approval: "档案审批",
  custody: "档案保管",
  watermark_exemption: "无水印审批",
};
const custodyLabels = { loan: "借阅", transfer: "移交", review: "到期复核" };
const labels: Record<WorkState, string> = {
  open: "待处理",
  in_progress: "处理中",
  completed: "已完成",
  cancelled: "已取消或到期",
};
const statusOptions = [
  { value: "active", label: "未完成" },
  ...Object.entries(labels).map(([value, label]) => ({ value, label })),
  { value: "all", label: "全部状态" },
];
type Notice = {
  id: number;
  version_id: number | null;
  title: string | null;
  message: string;
  delivered_at: string;
  target_kind: WorkTarget["kind"] | null;
  target_id: number | null;
  read_at: string | null;
};

const emit = defineEmits<{ open: [target: WorkTarget] }>();
const tab = ref<"inbox" | "notices">("inbox");
const loading = ref(false);
const failed = ref(false);
const unread = ref(false);
const offset = ref(0);
const responsibility = ref<"assigned" | "submitted" | "collaborator" | "substitute">("assigned");
const kind = ref<WorkKind | "all">("all");
const status = ref("active");
const busy = ref(false);
const workHasMore = ref(false);
const approvals = ref<InboxItem[]>([]);
const notices = ref<Notice[]>([]);
const marking = reactive(new Set<number>());
const hasMore = computed(() =>
  tab.value === "inbox" ? workHasMore.value : notices.value.length === 50
);
const active = (item: InboxItem) => item.status === "open" || item.status === "in_progress";
let lastLoad = 0;
const formatTime = (value: string) => new Date(value).toLocaleString();

async function load(page: number) {
  const request = ++lastLoad;
  loading.value = true;
  failed.value = false;
  try {
    if (tab.value === "inbox") {
      const result = await api<{ items: InboxItem[]; has_more: boolean }>("/work-items", {
        params: {
          offset: page,
          responsibility: responsibility.value,
          status: status.value,
          kind: kind.value,
        },
      });
      if (request !== lastLoad) return;
      approvals.value = result.items;
      workHasMore.value = result.has_more;
    } else {
      const result = await api<Notice[]>("/notifications", {
        params: { offset: page, unread: unread.value },
      });
      if (request !== lastLoad) return;
      notices.value = result;
    }
    offset.value = page;
  } catch {
    if (request === lastLoad) failed.value = true;
  } finally {
    if (request === lastLoad) loading.value = false;
  }
}

function taskLabel(entry: InboxItem) {
  return entry.kind === "custody" && entry.business_type
    ? custodyLabels[entry.business_type]
    : kindLabels[entry.kind];
}

function formatDeadline(entry: InboxItem) {
  return entry.due_at ? "受理期限 " + formatTime(entry.due_at) : "到期日 " + entry.due_on;
}

function openWork(entry: InboxItem) {
  emit("open", {
    kind:
      entry.kind === "watermark_exemption" && responsibility.value === "submitted"
        ? "archive_delivery"
        : entry.kind,
    versionId: entry.version_id,
    recordId: entry.id,
    withdrawn: !entry.title,
  });
}

async function escalate(entry: InboxItem) {
  const outcome = await ElMessageBox.prompt("填写启用替补审核人的原因", "升级待办", {
    inputType: "textarea",
    inputValidator: (value) =>
      (!!value?.trim() && value.trim().length <= 250) || "请输入 1 至 250 字",
  }).catch(() => undefined);
  if (outcome) await act(entry, "escalate", outcome.value.trim());
}

async function act(
  entry: InboxItem,
  action: "start" | "remind" | "collaborate" | "escalate",
  reason?: string
) {
  if (busy.value || loading.value) return;
  busy.value = true;
  try {
    await api(`/work-items/${entry.id}/actions`, {
      method: "post",
      data: { action, revision: entry.revision, reason },
    });
  } catch {
    // The request client displays the error.
  } finally {
    await load(offset.value);
    busy.value = false;
  }
}

async function readNotice(entry: Notice) {
  if (entry.read_at || marking.has(entry.id)) return;
  marking.add(entry.id);
  try {
    const result = await api<{ read_at: string }>(`/notifications/${entry.id}/read`, {
      method: "post",
    });
    entry.read_at = result.read_at;
    if (unread.value) await load(0);
  } catch {
    // The request client displays the error.
  } finally {
    marking.delete(entry.id);
  }
}

async function openNotice(entry: Notice) {
  if (busy.value || !entry.version_id) return;
  busy.value = true;
  try {
    const current = await api<Notice>(`/notifications/${entry.id}`);
    await readNotice(entry);
    if (current.version_id && current.target_kind) {
      emit("open", {
        kind: current.target_kind,
        versionId: current.version_id,
        recordId: current.target_id ?? undefined,
      });
    } else {
      await load(offset.value);
    }
  } catch {
    await load(offset.value);
  } finally {
    busy.value = false;
  }
}

onMounted(() => void load(0));
</script>

<style scoped>
.work-items,
.entries {
  display: grid;
  gap: 0.75rem;
}
.entries {
  padding: 0;
  margin: 0;
  list-style: none;
}
.entries li {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem;
  border-bottom: 1px solid var(--el-border-color-light);
  padding-bottom: 0.5rem;
  overflow-wrap: anywhere;
}
.entries p {
  margin: 0.25rem 0 0;
  color: var(--el-text-color-secondary);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.filter {
  width: 8.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
</style>
