<template>
  <section v-loading="loading" class="schedule">
    <p v-if="failed" role="alert">日程加载失败。<ElButton link @click="load()">重试</ElButton></p>
    <template v-if="state">
      <div class="actions">
        <ElTag v-if="state.version">第 {{ state.version.number }} 版</ElTag>
        <ElTag v-if="state.cancelled" type="info">会议已取消</ElTag>
        <ElButton
          v-if="state.can_manage && !editing && state.version?.active !== false"
          type="primary"
          @click="edit"
          >编辑排程</ElButton
        >
        <ElButton v-if="!editing" @click="load()">刷新当前日程</ElButton>
        <ElButton
          v-if="!editing && state.version && (state.can_manage || state.can_view_history)"
          @click="dispatchOpen = true"
          >调度回执与到场</ElButton
        >
      </div>
      <p v-if="state.version?.reason && !editing">调整说明 {{ state.version.reason }}</p>
      <div v-if="versions.length && !editing" class="actions">
        <ElSelect
          v-model="selected"
          placeholder="查看历史版本"
          aria-label="排程历史版本"
          @change="(value) => load(value)"
        >
          <ElOption
            v-for="row in versions"
            :key="row.number"
            :value="row.number"
            :label="'第 ' + row.number + ' 版 · ' + (row.active ? '当前' : '历史')"
          />
        </ElSelect>
        <ElButton v-if="moreVersions" link @click="loadHistory(versions.length)">更早版本</ElButton>
      </div>
      <template v-if="!editing">
        <p v-if="!state.plan.tasks.length">暂无现场任务。</p>
        <ul v-else class="agenda">
          <li v-for="task in chronological" :key="task.key">
            <strong>{{ task.title }}</strong>
            <p>
              {{ taskDate(task) }} · {{ task.minutes }} 分钟 · {{ siteName(task.site) }} ·
              {{ priorities[task.priority] }}优先级
            </p>
            <p v-if="task.team">执行组 {{ task.team }}</p>
            <p v-if="task.staff.length">
              {{
                task.staff
                  .map(
                    (row) => person(row.user_id) + (row.mode === "remote" ? "（远程）" : "（到场）")
                  )
                  .join("、")
              }}
            </p>
            <p v-if="task.predecessors.length">
              前置 {{ task.predecessors.map((key) => taskName(key)).join("、") }}
            </p>
          </li>
        </ul>
      </template>

      <ElForm
        v-else-if="options"
        label-position="top"
        :disabled="working"
        @submit.prevent="publish"
      >
        <details>
          <summary>场地、人员时间窗和移动时间</summary>
          <h4>场地</h4>
          <section v-for="(site, index) in draft.sites" :key="site.key" class="card">
            <div class="fields">
              <ElFormItem label="场地名称"
                ><ElInput v-model="site.name" maxlength="100"
              /></ElFormItem>
              <ElFormItem label="院区">
                <ElSelect v-model="site.campus_id">
                  <ElOption
                    v-for="row in options.campuses"
                    :key="row.id"
                    :value="row.id"
                    :label="row.name"
                  />
                </ElSelect>
              </ElFormItem>
            </div>
            <ScheduleWindows v-model="site.windows" />
            <ElButton link type="danger" @click="draft.sites.splice(index, 1)">移除场地</ElButton>
          </section>
          <ElButton
            :disabled="draft.sites.length >= 30"
            @click="
              draft.sites.push({
                key: newKey(),
                name: '',
                campus_id: options.campuses[0]?.id,
                windows: [],
              })
            "
            >添加场地</ElButton
          >
          <h4>人员可用时段</h4>
          <section v-for="(row, index) in draft.availability" :key="index" class="card">
            <ElSelect
              v-model="row.user_id"
              filterable
              placeholder="选择人员"
              aria-label="可用时段人员"
            >
              <ElOption
                v-for="member in options.members"
                :key="member.id"
                :value="member.id"
                :label="member.name"
              />
            </ElSelect>
            <ScheduleWindows v-model="row.windows" />
            <ElButton link type="danger" @click="draft.availability.splice(index, 1)"
              >移除人员时间窗</ElButton
            >
          </section>
          <ElButton
            :disabled="draft.availability.length >= 150"
            @click="
              draft.availability.push({ user_id: undefined, windows: [{ start: '', end: '' }] })
            "
            >指定人员时间窗</ElButton
          >
          <h4>跨院区移动</h4>
          <ElFormItem label="默认移动分钟数"
            ><ElInputNumber
              v-model="draft.default_travel_minutes"
              :min="0"
              :max="480"
              :precision="0"
          /></ElFormItem>
          <section v-for="(row, index) in draft.travel" :key="index" class="card">
            <div class="fields">
              <ElFormItem label="起点院区">
                <ElSelect v-model="row.from_campus"
                  ><ElOption
                    v-for="site in options.campuses"
                    :key="site.id"
                    :value="site.id"
                    :label="site.name"
                /></ElSelect>
              </ElFormItem>
              <ElFormItem label="终点院区">
                <ElSelect v-model="row.to_campus"
                  ><ElOption
                    v-for="site in options.campuses"
                    :key="site.id"
                    :value="site.id"
                    :label="site.name"
                /></ElSelect>
              </ElFormItem>
              <ElFormItem label="移动分钟数"
                ><ElInputNumber v-model="row.minutes" :min="0" :max="480" :precision="0"
              /></ElFormItem>
            </div>
            <ElButton link type="danger" @click="draft.travel.splice(index, 1)">移除路线</ElButton>
          </section>
          <ElButton
            :disabled="draft.travel.length >= 100"
            @click="
              draft.travel.push({ from_campus: undefined, to_campus: undefined, minutes: 30 })
            "
            >添加路线</ElButton
          >
        </details>
        <h4>任务安排</h4>
        <details v-for="task in draft.tasks" :key="task.key" class="card" open>
          <summary>
            {{ task.title || "新现场任务" }} · {{ task.start ? taskDate(task) : "待排期" }}
          </summary>
          <div class="fields">
            <ElFormItem label="任务名称"
              ><ElInput v-model="task.title" maxlength="150"
            /></ElFormItem>
            <ElFormItem label="执行组"><ElInput v-model="task.team" maxlength="80" /></ElFormItem>
            <ElFormItem label="优先级">
              <ElSelect v-model="task.priority"
                ><ElOption
                  v-for="(label, value) in priorities"
                  :key="value"
                  :value="value"
                  :label="label"
              /></ElSelect>
            </ElFormItem>
            <ElFormItem label="开始时间"
              ><ElInput v-model="task.start" type="datetime-local" aria-label="任务开始"
            /></ElFormItem>
            <ElFormItem label="预计分钟数"
              ><ElInputNumber v-model="task.minutes" :min="1" :max="720" :precision="0"
            /></ElFormItem>
            <ElFormItem label="场地">
              <ElSelect v-model="task.site" clearable :value-on-clear="null">
                <ElOption
                  v-for="site in draft.sites"
                  :key="site.key"
                  :value="site.key"
                  :label="site.name"
                />
              </ElSelect>
            </ElFormItem>
            <ElFormItem label="前置任务">
              <ElSelect v-model="task.predecessors" multiple filterable>
                <ElOption
                  v-for="row in draft.tasks.filter((item) => item.key !== task.key)"
                  :key="row.key"
                  :value="row.key"
                  :label="row.title || '未命名任务'"
                />
              </ElSelect>
            </ElFormItem>
            <ElFormItem v-if="options.decisions.length" label="关联决议任务">
              <ElSelect v-model="task.decision_id" clearable :value-on-clear="null">
                <ElOption
                  v-for="row in options.decisions"
                  :key="row.id"
                  :value="row.id"
                  :label="row.title"
                />
              </ElSelect>
            </ElFormItem>
          </div>
          <div v-for="(row, index) in task.staff" :key="index" class="actions staff">
            <ElSelect v-model="row.user_id" filterable placeholder="选择人员" aria-label="任务人员">
              <ElOption
                v-for="member in options.members"
                :key="member.id"
                :value="member.id"
                :label="member.name"
              />
            </ElSelect>
            <ElSelect v-model="row.mode" aria-label="到场方式">
              <ElOption value="onsite" label="必须到场" /><ElOption
                value="remote"
                label="远程参与"
              />
            </ElSelect>
            <ElButton link type="danger" @click="task.staff.splice(index, 1)">移除人员</ElButton>
          </div>
          <div class="actions">
            <ElButton
              link
              :disabled="task.staff.length >= 20"
              @click="task.staff.push({ user_id: undefined, mode: 'onsite' })"
              >添加任务人员</ElButton
            >
            <ElButton link type="danger" @click="removeTask(task.key)">移除任务</ElButton>
          </div>
        </details>
        <div class="actions">
          <ElButton :disabled="draft.tasks.length >= 80" @click="addTask">新增现场任务</ElButton>
          <ElButton @click="check">检查冲突</ElButton>
        </div>
        <p v-if="checked && !conflicts.length" role="status">当前安排未发现冲突。</p>
        <ul v-if="conflicts.length" class="conflicts" role="alert">
          <li v-for="(item, index) in conflicts" :key="index">{{ describeIssue(item) }}</li>
        </ul>
        <ElFormItem label="调整说明"
          ><ElInput v-model="reason" maxlength="250" type="textarea"
        /></ElFormItem>
        <div class="actions">
          <ElButton
            type="primary"
            native-type="submit"
            :disabled="!reason.trim()"
            :loading="working"
            >保存并生效</ElButton
          >
          <ElButton @click="editing = false">取消调整</ElButton>
        </div>
      </ElForm>
      <details v-if="graphTasks.length">
        <summary>查看任务依赖图</summary>
        <ScheduleGraph :tasks="graphTasks" />
      </details>
      <ElDialog
        v-model="dispatchOpen"
        title="调度回执与到场"
        width="min(94vw, 720px)"
        append-to-body
        destroy-on-close
      >
        <FieldDispatch
          v-if="dispatchOpen && state.version"
          :key="state.version.number"
          :meeting-id="meetingId"
          :number="state.version.number"
          :tasks="state.plan.tasks"
          :people="options?.members || []"
        />
      </ElDialog>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, newKey } from "../archive/intake";
import ScheduleWindows from "./schedule-windows.vue";
import FieldDispatch from "./field-dispatch.vue";
import {
  issueLabels,
  priorities,
  type Conflict,
  type Plan,
  type ScheduleVersion,
  type Task,
} from "./schedule-types";

const ScheduleGraph = defineAsyncComponent(() => import("./schedule-graph.vue"));
type Named = { id: number; name: string };
type Options = { members: Named[]; campuses: Named[]; decisions: { id: number; title: string }[] };
type State = {
  plan: Plan;
  version: ScheduleVersion | null;
  can_manage: boolean;
  can_view_history?: boolean;
  cancelled: boolean;
};
const props = defineProps<{ meetingId: number }>();
const base = "/meetings/" + props.meetingId + "/field-schedule";
const state = ref<State>();
const options = ref<Options>();
const versions = ref<ScheduleVersion[]>([]);
const moreVersions = ref(false);
const selected = ref<number>();
const loading = ref(false);
const failed = ref(false);
const working = ref(false);
const editing = ref(false);
const dispatchOpen = ref(false);
const draft = ref<Plan>({
  sites: [],
  availability: [],
  travel: [],
  default_travel_minutes: 30,
  tasks: [],
});
const reason = ref("");
const checked = ref(false);
const conflicts = ref<Conflict[]>([]);
let request = 0;
let key = newKey();
let lastBody = "";
const graphTasks = computed(() =>
  editing.value ? draft.value.tasks : state.value?.plan.tasks || []
);
const chronological = computed(() =>
  [...(state.value?.plan.tasks || [])].sort((a, b) =>
    (a.start || "~").localeCompare(b.start || "~")
  )
);
async function loadHistory(offset = 0) {
  try {
    const page = await api<{ items: ScheduleVersion[]; has_more: boolean }>(base + "/history", {
      params: { offset },
    });
    versions.value = offset ? [...versions.value, ...page.items] : page.items;
    moreVersions.value = page.has_more;
  } catch {
    moreVersions.value = false;
  }
}
async function load(number?: number) {
  const current = ++request;
  loading.value = true;
  failed.value = false;
  try {
    const data = await api<State>(base, { params: { number } });
    if (current !== request) return;
    state.value = data;
    selected.value = data.version?.number;
    if (data.can_manage || data.can_view_history) {
      const config = await api<Options>(base + "/options");
      if (current === request) options.value = config;
      if (!number) await loadHistory();
    }
  } catch {
    if (current === request) failed.value = true;
  } finally {
    if (current === request) loading.value = false;
  }
}
function local(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
function planDates(plan: Plan, format: (input: string) => string) {
  for (const site of [...plan.sites, ...plan.availability]) {
    for (const window of site.windows) {
      window.start = format(window.start);
      window.end = format(window.end);
    }
  }
  for (const task of plan.tasks) task.start = task.start ? format(task.start) : null;
  return plan;
}
function copy(plan: Plan): Plan {
  return JSON.parse(JSON.stringify(plan)) as Plan;
}
function edit() {
  if (!state.value || !options.value) return;
  draft.value = planDates(copy(state.value.plan), local);
  reason.value = "";
  conflicts.value = [];
  checked.value = false;
  key = newKey();
  lastBody = "";
  editing.value = true;
}
function taskName(id?: string | null) {
  return graphTasks.value.find((row) => row.key === id)?.title || "未命名任务";
}
function siteName(key: string | null) {
  const site = state.value?.plan.sites.find((row) => row.key === key);
  if (!site) return "无固定场地";
  const campus =
    options.value?.campuses.find((row) => row.id === site.campus_id)?.name ||
    "院区 #" + site.campus_id;
  return campus + " · " + site.name;
}
function person(id?: number) {
  return (
    options.value?.members.find((row) => row.id === id)?.name ||
    (state.value?.can_manage ? "人员 #" + id : "本人")
  );
}
function taskDate(task: Task) {
  return task.start ? new Date(task.start).toLocaleString() : "待排期";
}
function addTask() {
  draft.value.tasks.push({
    key: newKey(),
    title: "",
    team: "",
    priority: "normal",
    minutes: 30,
    predecessors: [],
    staff: [],
    site: null,
    start: null,
    decision_id: null,
  });
}
function removeTask(key: string) {
  draft.value.tasks = draft.value.tasks.filter((row) => row.key !== key);
  for (const task of draft.value.tasks)
    task.predecessors = task.predecessors.filter((id) => id !== key);
}
function describeIssue(item: Conflict) {
  const parts = [issueLabels[item.code] || item.code];
  if (item.task) parts.push(taskName(item.task));
  if (item.other_task) parts.push(taskName(item.other_task));
  if (item.tasks) parts.push(item.tasks.map(taskName).join(" → "));
  if (item.person_id) parts.push(person(item.person_id));
  if (item.site) parts.push(draft.value.sites.find((row) => row.key === item.site)?.name || "场地");
  if (item.external) parts.push("涉及其他会议的已排日程");
  if (item.required_minutes != null) parts.push("需 " + item.required_minutes + " 分钟");
  return parts.join(" · ");
}
function outgoing() {
  try {
    return planDates(copy(draft.value), (value) => new Date(value).toISOString());
  } catch {
    ElMessage.warning("请补齐有效的时间窗起止时间");
    return;
  }
}
async function check() {
  const data = outgoing();
  if (!data || working.value) return;
  working.value = true;
  checked.value = false;
  try {
    const result = await api<{ conflicts: Conflict[] }>(base + "/check", { method: "post", data });
    conflicts.value = result.conflicts;
    checked.value = true;
  } catch {
    conflicts.value = [];
  } finally {
    working.value = false;
  }
}
async function publish() {
  const plan = outgoing();
  if (!plan || working.value || !reason.value.trim()) return;
  const data = {
    ...plan,
    reason: reason.value.trim(),
    base_version: state.value?.version?.number ?? 0,
  };
  const fingerprint = JSON.stringify(data);
  if (lastBody && lastBody !== fingerprint) key = newKey();
  lastBody = fingerprint;
  working.value = true;
  try {
    await api(base, { method: "post", data, headers: { "Idempotency-Key": key } });
    editing.value = false;
    await load();
  } catch {
    working.value = false;
    await check();
  } finally {
    working.value = false;
  }
}
onMounted(() => void load());
watch(
  draft,
  () => {
    checked.value = false;
    conflicts.value = [];
  },
  { deep: true }
);
</script>

<style scoped>
.schedule {
  display: grid;
  gap: 0.65rem;
  overflow-wrap: anywhere;
}
.schedule h4,
.schedule p {
  margin: 0.35rem 0;
}
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
  gap: 0 0.7rem;
  margin-top: 0.55rem;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
.actions :deep(.el-select) {
  width: min(100%, 14rem);
}
.agenda {
  list-style: none;
  margin: 0;
  padding: 0;
}
.agenda li,
.card {
  border: 1px solid var(--el-border-color-light);
  border-radius: 0.4rem;
  padding: 0.65rem;
  margin-bottom: 0.5rem;
}
.staff {
  margin: 0.35rem 0;
}
.conflicts {
  color: var(--el-color-danger);
  padding-left: 1.25rem;
}
</style>
