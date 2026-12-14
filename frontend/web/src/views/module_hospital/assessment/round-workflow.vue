<template>
  <section v-loading="loading" class="review-panel">
    <p v-if="failed" role="alert">轮次流程加载失败。<ElButton link @click="load">重试</ElButton></p>
    <template v-if="workflow">
      <div class="actions">
        <ElTag>{{ roundStates[workflow.status] }}</ElTag>
        <span>科室审核通过 {{ workflow.ready_count }} / {{ workflow.item_count }} 条</span>
        <span v-if="workflow.reviewer_id">院级复核人 #{{ workflow.reviewer_id }}</span>
      </div>
      <ElForm
        v-if="workflow.can_submit"
        label-position="top"
        :disabled="saving"
        @submit.prevent="act('submit')"
      >
        <ElFormItem label="院级复核人"
          ><AssessmentPeople v-model="reviewer" :path="reviewersPath"
        /></ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="!reviewer" :loading="saving"
          >提交院级复核</ElButton
        >
      </ElForm>
      <div class="actions">
        <ElButton
          v-if="workflow.can_review"
          type="primary"
          :disabled="saving"
          @click="act('approve')"
          >院级复核通过</ElButton
        >
        <ElButton v-if="workflow.can_review" :disabled="saving" @click="act('return')"
          >退回本轮</ElButton
        >
        <ElButton v-if="workflow.can_recall" :disabled="saving" @click="act('recall')"
          >撤回本次提交</ElButton
        >
      </div>
      <h4>轮次提交与复核记录</h4>
      <p v-if="!workflow.history.length">暂无办理记录。</p>
      <ul v-else class="events">
        <li v-for="event in workflow.history" :key="event.id">
          <strong>{{ roundActions[event.action] }} · 修订 {{ event.revision }}</strong>
          <p>
            #{{ event.actor_id }} · {{ new Date(event.created_at).toLocaleString() }} ·
            {{ event.reason }}
          </p>
        </li>
      </ul>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import AssessmentPeople from "./assessment-people.vue";
import {
  actionReason,
  roundActions,
  roundStates,
  type ReviewEvent,
  type RoundState,
} from "./review-ui";

type Workflow = {
  status: RoundState;
  revision: number;
  reviewer_id: number | null;
  item_count: number;
  ready_count: number;
  can_submit: boolean;
  can_review: boolean;
  can_recall: boolean;
  history: ReviewEvent[];
};
const props = defineProps<{ path: string; reviewersPath: string }>();
const emit = defineEmits<{ change: [status: RoundState, revision: number] }>();
const reviewer = ref<number>();
const workflow = ref<Workflow>();
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    workflow.value = await api<Workflow>(props.path + "/workflow");
    emit("change", workflow.value.status, workflow.value.revision);
  } catch {
    workflow.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function act(action: "submit" | "approve" | "return" | "recall") {
  const revision = workflow.value?.revision;
  if (saving.value || revision == null || (action === "submit" && !reviewer.value)) return;
  const prompt =
    action === "return" ? "退回会重新开放本轮各条目。请填写原因。" : "填写办理说明及依据";
  const reason = await actionReason(roundActions[action] || "办理", prompt);
  if (!reason) return;
  saving.value = true;
  try {
    const route = action === "submit" || action === "recall" ? action : "decision";
    const data =
      action === "submit"
        ? { revision, reason, reviewer_id: reviewer.value }
        : action === "recall"
          ? { revision, reason }
          : { revision, reason, decision: action };
    await api(props.path + "/" + route, { method: "post", data });
  } catch {
    // Refresh in case another reviewer has acted.
  } finally {
    await load();
    saving.value = false;
  }
}
onMounted(() => void load());
</script>
<style scoped>
.review-panel,
.events {
  display: grid;
  gap: 0.65rem;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.events {
  margin: 0;
  padding-left: 1.25rem;
  overflow-wrap: anywhere;
}
h4,
p {
  margin: 0;
}
</style>
