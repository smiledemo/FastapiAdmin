<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";

const AUTO_PROJECT_ID = "__auto__";
import ProjectSelector from "./ProjectSelector.vue";
import ModelSelector from "./ModelSelector.vue";
import {
  applyFrequencyChange,
  buildCronExpression,
  dayOptions,
  monthOptions,
  parseCronExpression,
  scheduleFrequencies,
  weekdayOptions,
} from "./scheduleFrequency";

const props = defineProps({
  job: { type: Object, default: null },
  agents: { type: Array, default: () => [] },
  saving: { type: Boolean, default: false },
  saveState: { type: String, default: "idle" },
  error: { type: String, default: "" },
});
const emit = defineEmits(["change"]);

const defaultSchedule = {
  frequency: "daily",
  time: "09:00",
  weekdays: [1],
  dayOfMonth: 1,
  month: 1,
  cronExpression: "0 9 * * *",
};

const agentValues = computed(() =>
  props.agents.map((agent) => agent.slug || agent.id).filter(Boolean)
);

function initialForm(job) {
  const schedule = job ? parseCronExpression(job.cron_expression) : defaultSchedule;
  return {
    name: job?.name ?? "新建定时任务",
    prompt: job?.prompt || "",
    project_id: job?.project_id || "",
    agent_slug: job?.agent_slug || agentValues.value[0] || "",
    ...schedule,
    cronExpression:
      schedule?.cronExpression || buildCronExpression(schedule) || defaultSchedule.cronExpression,
    model_spec: job?.model_spec || "",
    timezone: job?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai",
    tool_approval_mode: job?.tool_approval_mode || "default",
  };
}

const form = reactive(initialForm(props.job));
let hydrating = false;
const nameInput = ref(null);
/** 打开配置时选中名称，方便直接改名。 */
function focusName() {
  nameInput.value?.focus({ preventScroll: true });
  nameInput.value?.select();
}

onMounted(focusName);

const daysInSelectedMonth = computed(() => {
  if (form.frequency !== "yearly") return 31;
  if (Number(form.month) === 2) return 28;
  return [4, 6, 9, 11].includes(Number(form.month)) ? 30 : 31;
});
const availableDayOptions = computed(() => dayOptions.slice(0, daysInSelectedMonth.value));

const saveLabel = computed(() => {
  if (!props.job && props.saveState === "invalid") return "填写完整后自动创建";
  if (props.saveState === "dirty") return "等待自动保存";
  if (props.saveState === "saving" || props.saving) return "正在保存";
  if (props.saveState === "saved") return "已自动保存";
  if (props.saveState === "error") return "保存失败";
  if (props.saveState === "invalid") return "补全必填项后自动保存";
  return props.job ? "修改会自动保存" : "填写完整后自动创建";
});

function validationMessage() {
  if (!form.name.trim()) return "请输入任务名称";
  if (!form.prompt.trim()) return "请输入任务指令";
  if (!form.project_id || form.project_id === AUTO_PROJECT_ID) return "请选择一个 Project";
  if (!form.agent_slug) return "请选择执行智能体";
  if (form.frequency === "weekly" && !form.weekdays.length) return "请至少选择一个执行日";
  if (form.frequency !== "custom" && !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(form.time)) {
    return "请选择执行时间";
  }
  if (form.frequency === "custom" && (form.cronExpression || "").trim().split(/\s+/).length !== 5) {
    return "请输入有效的五段 Cron 表达式";
  }
  return "";
}

function changePayload() {
  const validationError = validationMessage();
  if (validationError) return { error: validationError, payload: null };
  return {
    error: "",
    payload: {
      name: form.name.trim(),
      prompt: form.prompt.trim(),
      project_id: form.project_id,
      agent_slug: form.agent_slug,
      cron_expression: buildCronExpression(form),
      model_spec: form.model_spec,
      timezone: form.timezone,
      tool_approval_mode: form.tool_approval_mode,
    },
  };
}

watch(agentValues, (values) => {
  if (!form.agent_slug && values.length) form.agent_slug = values[0];
});

watch(daysInSelectedMonth, (days) => {
  if (form.dayOfMonth > days) form.dayOfMonth = days;
});

watch(
  () => props.job?.id,
  async (jobId, previousJobId) => {
    if (jobId === previousJobId) return;
    hydrating = true;
    Object.assign(form, initialForm(props.job));
    await nextTick();
    hydrating = false;
    if (previousJobId || !jobId) focusName();
  }
);

watch(
  form,
  () => {
    if (!hydrating) emit("change", changePayload());
  },
  { deep: true }
);

/** 切换频率并保留切换前的结构化 Cron。 */
function changeFrequency(frequency) {
  Object.assign(form, applyFrequencyChange(form, frequency));
}
</script>
<template>
  <ElForm label-position="top" class="schedule-editor"
    ><div class="manage-toolbar">
      <input ref="nameInput" v-model="form.name" maxlength="255" aria-label="任务名称" /><small>{{
        saveLabel
      }}</small>
    </div>
    <ElAlert v-if="error" :title="error" type="error" :closable="false" /><ElFormItem
      label="任务指令"
      required
      ><ElInput v-model="form.prompt" type="textarea" :rows="5" maxlength="32000"
    /></ElFormItem>
    <ElFormItem label="运行于 Project" required
      ><ProjectSelector v-model="form.project_id"
    /></ElFormItem>
    <ElFormItem label="执行智能体" required
      ><ElSelect v-model="form.agent_slug" filterable
        ><ElOption
          v-for="agent in agents"
          :key="agent.slug || agent.id"
          :value="agent.slug || agent.id"
          :label="agent.name" /></ElSelect
    ></ElFormItem>
    <ElFormItem label="模型"><ModelSelector v-model="form.model_spec" /></ElFormItem>
    <ElFormItem label="工具审批"
      ><ElSelect v-model="form.tool_approval_mode"
        ><ElOption value="default" label="默认审批" /><ElOption
          value="always_trust"
          label="始终信任" /></ElSelect
    ></ElFormItem>
    <ElFormItem label="执行频率"
      ><ElSelect :model-value="form.frequency" @change="changeFrequency"
        ><ElOption
          v-for="item in scheduleFrequencies"
          :key="item.value"
          :value="item.value"
          :label="item.label" /></ElSelect
    ></ElFormItem>
    <ElFormItem v-if="form.frequency === 'weekly'" label="执行日"
      ><ElCheckboxGroup v-model="form.weekdays"
        ><ElCheckbox v-for="item in weekdayOptions" :key="item.value" :value="item.value">{{
          item.label
        }}</ElCheckbox></ElCheckboxGroup
      ></ElFormItem
    >
    <ElFormItem v-if="form.frequency === 'yearly'" label="月份"
      ><ElSelect v-model="form.month"
        ><ElOption v-for="item in monthOptions" :key="item.value" v-bind="item" /></ElSelect
    ></ElFormItem>
    <ElFormItem v-if="['monthly', 'yearly'].includes(form.frequency)" label="日期"
      ><ElSelect v-model="form.dayOfMonth"
        ><ElOption v-for="item in availableDayOptions" :key="item.value" v-bind="item" /></ElSelect
    ></ElFormItem>
    <ElFormItem v-if="form.frequency !== 'custom'" label="执行时间"
      ><ElInput v-model="form.time" type="time"
    /></ElFormItem>
    <ElFormItem v-else label="五段 Cron 表达式"
      ><ElInput v-model="form.cronExpression" /></ElFormItem
    ><ElFormItem label="IANA 时区"><ElInput v-model="form.timezone" /></ElFormItem
  ></ElForm>
</template>
