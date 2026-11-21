<script setup>
import { computed, ref, onMounted, onUnmounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { agentApi } from "./api";
import { useAuth } from "@/hooks/core/useAuth";
import ProjectSelector from "./ProjectSelector.vue";
import MarkdownPreview from "../extensions/components/MarkdownPreview.vue";
const route = useRoute(),
  router = useRouter();
const { hasAuth } = useAuth({ menuOnly: true });
const canManageAgents = computed(() => hasAuth("module_ai:agents:query"));
const threadId = ref(String(route.query.thread_id || crypto.randomUUID())),
  agentId = ref(String(route.query.agent_id || "")),
  projectId = ref(""),
  title = ref("智能体对话"),
  messages = ref([]),
  runs = ref([]),
  prompt = ref(""),
  sending = ref(false),
  loading = ref(false);
const busy = computed(
  () => sending.value || runs.value.some((r) => ["running", "pending"].includes(r.status))
);
let timer,
  requestId = "";
async function load() {
  const result = await agentApi.history(threadId.value);
  messages.value = result.history || [];
  runs.value = result.runs || [];
  agentId.value = result.thread.agent_id;
  projectId.value = result.thread.project_id;
  title.value = result.thread.title || "智能体对话";
}
async function send() {
  if (busy.value || !prompt.value.trim()) return;
  if (!projectId.value) {
    ElMessage.warning("请选择 Project");
    return;
  }
  sending.value = true;
  requestId ||= crypto.randomUUID();
  try {
    await agentApi.chat({
      request_id: requestId,
      agent_slug: agentId.value,
      project_id: projectId.value,
      thread_id: threadId.value,
      prompt: prompt.value.trim(),
    });
    requestId = "";
    prompt.value = "";
    await router.replace({ query: { thread_id: threadId.value } });
    await load();
  } catch (e) {
    ElMessage.error(e.message || "发送失败");
  } finally {
    sending.value = false;
  }
}
const pendingApproval = computed(() =>
  runs.value.findLast((run) => run.status === "interrupted" && !run.resumed_by_run_id)
);
let resumeRequestId = "";
async function reviewTools(type) {
  const run = pendingApproval.value,
    actions = run?.interrupts?.[0]?.action_requests || [];
  if (!actions.length) return;
  resumeRequestId ||= crypto.randomUUID();
  sending.value = true;
  try {
    await agentApi.resume(run.id, {
      request_id: resumeRequestId,
      decisions: actions.map(() => ({ type })),
    });
    resumeRequestId = "";
    await load();
  } catch (e) {
    ElMessage.error(e.message || "审批失败");
  } finally {
    sending.value = false;
  }
}
onMounted(async () => {
  if (route.query.thread_id) {
    loading.value = true;
    try {
      await load();
    } catch (e) {
      ElMessage.error(e.message || "加载对话失败");
    } finally {
      loading.value = false;
    }
  }
  timer = setInterval(async () => {
    if (runs.value.some((r) => ["running", "pending"].includes(r.status))) {
      try {
        await load();
      } catch (e) {
        ElMessage.error(e.message || "刷新对话失败");
      }
    }
  }, 2500);
});
onUnmounted(() => clearInterval(timer));
</script>
<template>
  <div class="fa-full-height agent-manage-page" v-loading="loading">
    <div class="manage-toolbar">
      <ElButton
        @click="router.push({ name: canManageAgents ? 'AgentManage' : 'ScheduledAgents' })"
        >{{ canManageAgents ? "返回智能体管理" : "返回定时任务" }}</ElButton
      ><strong>{{ title }}</strong
      ><ElButton v-if="messages.length" @click="load">刷新</ElButton>
    </div>
    <div class="manage-content">
      <ElEmpty v-if="!messages.length" description="选择 Project，开始与智能体对话" /><ElCard
        v-for="message in messages"
        :key="message.id"
        class="chat-message"
        ><strong>{{ message.role === "user" ? "你" : "智能体" }}</strong
        ><MarkdownPreview :content="message.content" /></ElCard
      ><ElAlert
        v-for="run in runs.filter((r) => r.status === 'failed' || r.status === 'interrupted')"
        :key="run.id"
        :title="
          run.error_message ||
          (run.status === 'interrupted' ? '本次运行已暂停，等待工具审批' : '运行失败')
        "
        type="warning"
        :closable="false"
      />
    </div>
    <ElCard v-if="pendingApproval?.interrupts?.[0]?.action_requests?.length" class="chat-message">
      <strong>工具审批</strong>
      <div v-for="(action, index) in pendingApproval.interrupts[0].action_requests" :key="index">
        <p>{{ action.name }}</p>
        <pre>{{ JSON.stringify(action.args, null, 2) }}</pre>
      </div>
      <ElButton type="primary" :disabled="busy" @click="reviewTools('approve')"
        >允许并继续</ElButton
      >
      <ElButton :disabled="busy" @click="reviewTools('reject')">拒绝并继续</ElButton>
    </ElCard>
    <ProjectSelector v-if="!messages.length" v-model="projectId" /><ElInput
      v-model="prompt"
      type="textarea"
      :rows="3"
      maxlength="32000"
      :disabled="busy"
      placeholder="输入消息"
      @keydown.ctrl.enter="send"
    />
    <div class="manage-toolbar">
      <ElButton type="primary" :loading="busy" @click="send">{{
        busy ? "运行中" : "发送"
      }}</ElButton>
    </div>
  </div>
</template>
<style scoped>
.chat-message {
  margin-bottom: 16px;
}
</style>
