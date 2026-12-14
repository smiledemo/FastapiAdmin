<template>
  <section v-loading="loading" class="inbox">
    <div class="actions"><ElButton :disabled="loading" @click="load(0)">刷新</ElButton></div>
    <p v-if="failed" role="alert">申请加载失败，可刷新重试。</p>
    <p v-else-if="!rows.length">当前没有分派给您的无水印申请。</p>
    <article v-for="row in rows" :key="row.id" class="entry">
      <strong>{{ row.title }} · {{ exemptionLabels[row.status] }}</strong>
      <p>申请人编号 {{ row.requester_id }} · 用途 {{ row.purpose }}</p>
      <p>申请 {{ row.requested_hours }} 小时、{{ row.requested_uses }} 次</p>
      <p v-if="row.expires_at">
        有效至 {{ formatArchiveTime(row.expires_at) }} · 剩余 {{ row.remaining }} 次
      </p>
      <div class="actions">
        <ElButton link @click="emit('open', row.version_id)">打开档案</ElButton>
        <ElButton
          v-if="row.status === 'pending'"
          type="primary"
          :disabled="!!selected"
          @click="prepare(row, 'approve')"
          >批准</ElButton
        >
        <ElButton
          v-if="row.status === 'pending'"
          :disabled="!!selected"
          @click="prepare(row, 'reject')"
          >拒绝</ElButton
        >
        <ElButton
          v-if="row.status === 'approved'"
          type="danger"
          plain
          :disabled="!!selected"
          @click="prepare(row, 'revoke')"
          >撤销批准</ElButton
        >
      </div>
      <ElForm
        v-if="selected?.id === row.id"
        label-position="top"
        :disabled="saving"
        @submit.prevent="save"
      >
        <div v-if="decision === 'approve'" class="actions">
          <ElFormItem label="批准有效期（小时）"
            ><ElInputNumber v-model="hours" :min="1" :max="row.requested_hours" step-strict
          /></ElFormItem>
          <ElFormItem label="批准领取次数"
            ><ElInputNumber v-model="uses" :min="1" :max="row.requested_uses" step-strict
          /></ElFormItem>
        </div>
        <ElFormItem label="处理原因"
          ><ElInput v-model="reason" type="textarea" maxlength="250"
        /></ElFormItem>
        <div class="actions">
          <ElButton
            type="primary"
            native-type="submit"
            :loading="saving"
            :disabled="!reason.trim() || (decision === 'approve' && (!hours || !uses))"
            >{{ decisionLabels[decision] }}</ElButton
          >
          <ElButton @click="selected = undefined">取消</ElButton>
        </div>
      </ElForm>
    </article>
    <div class="actions">
      <ElButton v-if="offset > 0" :disabled="loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton v-if="rows.length === 50" :disabled="loading" @click="load(offset + 50)"
        >下一页</ElButton
      >
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, newKey } from "./intake";
import { exemptionLabels, formatArchiveTime, type Exemption } from "./watermark";

type Decision = "approve" | "reject" | "revoke";
const props = defineProps<{ exemptionId?: number }>();
const emit = defineEmits<{ open: [versionId: number] }>();
const decisionLabels = { approve: "确认批准", reject: "确认拒绝", revoke: "确认撤销" };
const rows = ref<Exemption[]>([]);
const selected = ref<Exemption>();
const decision = ref<Decision>("approve");
const reason = ref("");
const hours = ref(1);
const uses = ref(1);
const loading = ref(false);
const failed = ref(false);
const saving = ref(false);
const offset = ref(0);
let decisionKey: { payload: string; key: string } | undefined;

async function load(page: number) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    rows.value = await api("/archive-watermark-exemptions/inbox", {
      params: { offset: page, exemption_id: props.exemptionId },
    });
    offset.value = page;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

function prepare(row: Exemption, value: Decision) {
  selected.value = row;
  decision.value = value;
  reason.value = "";
  hours.value = row.requested_hours;
  uses.value = row.requested_uses;
  decisionKey = undefined;
}

async function save() {
  const row = selected.value;
  if (saving.value || !row || !reason.value.trim()) return;
  const data = {
    decision: decision.value,
    revision: row.revision,
    reason: reason.value.trim(),
    hours: decision.value === "approve" ? hours.value : undefined,
    uses: decision.value === "approve" ? uses.value : undefined,
  };
  const payload = JSON.stringify(data);
  if (decisionKey?.payload !== payload) decisionKey = { payload, key: newKey() };
  saving.value = true;
  try {
    await api(`/archive-watermark-exemptions/${row.id}/decisions`, {
      method: "post",
      data,
      headers: { "Idempotency-Key": decisionKey.key },
    });
    selected.value = undefined;
    ElMessage.success("审批已处理");
    await load(offset.value);
  } catch {
    // Repeat the same decision with the same request key after a lost reply.
  } finally {
    saving.value = false;
  }
}

onMounted(() => void load(0));
</script>

<style scoped>
.inbox,
.entry {
  display: grid;
  gap: 0.65rem;
}
.entry {
  padding-bottom: 0.65rem;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.inbox p {
  margin: 0;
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
</style>
