<template>
  <section v-loading="busy">
    <p v-if="error" role="alert">{{ error }}</p>
    <h4>修订 {{ bundle.revision }} · 变更审批</h4>
    <p>复核前请检查下方冻结定义与变更影响。登记人和提交人须回避复核，撤回仅限原提交人。</p>
    <template v-if="actions.length">
      <ElInput v-model.trim="reason" placeholder="办理理由" maxlength="600" />
      <ElInput v-model.trim="evidence" placeholder="审核凭据编号（选填）" />
      <ElPopconfirm
        v-for="action in actions"
        :key="action"
        :title="'确认' + labels[action] + '组合 #' + bundle.id + '？'"
        @confirm="act(action)"
      >
        <template #reference
          ><ElButton :disabled="!reason || busy">{{ labels[action] }}</ElButton></template
        >
      </ElPopconfirm>
    </template>
    <div class="bar">
      <ElButton @click="list('review-history')">审批记录</ElButton>
      <ElButton @click="list('timeline')">版本时间线</ElButton>
      <ElInputNumber
        v-model="baseline"
        :min="1"
        :precision="0"
        placeholder="基准组合 ID"
        @change="output = undefined"
      />
      <ElButton :disabled="!baseline || baseline === bundle.id" @click="list('compare')"
        >变更影响分析</ElButton
      >
    </div>
    <template v-if="output">
      <template v-if="mode === 'compare'">
        <p v-if="!output.comparable">不可比较 · {{ output.reason }}</p>
        <template v-else-if="output.changes">
          <p>变更 {{ output.changes.total }} 项 · {{ output.basis }}</p>
          <ElTable :data="output.changes.items">
            <ElTableColumn prop="section" label="类别" /><ElTableColumn prop="key" label="对象" />
            <ElTableColumn prop="kind" label="变化" /><ElTableColumn
              prop="properties"
              label="变更属性"
            />
          </ElTable>
          <h4>影响范围及待核实项</h4>
          <EvidenceView :data="output.impact" />
        </template>
      </template>
      <ElTable v-else :data="output.items" empty-text="暂无记录">
        <ElTableColumn prop="id" label="编号" />
        <template v-if="mode === 'review-history'">
          <ElTableColumn prop="actor_id" label="操作人" /><ElTableColumn label="操作"
            ><template #default="{ row }">{{ labels[row.action] }}</template></ElTableColumn
          >
          <ElTableColumn prop="reason" label="理由" /><ElTableColumn
            prop="occurred_at"
            label="时间"
          />
        </template>
        <template v-else
          ><ElTableColumn prop="version" label="版本" /><ElTableColumn
            prop="status"
            label="状态" /><ElTableColumn prop="created_at" label="登记时间"
        /></template>
      </ElTable>
      <LedgerPages
        :more="!!(output.changes?.has_more ?? output.has_more)"
        :offset="offset"
        :busy="busy"
        @page="(p) => list(mode, p)"
      />
      <details>
        <summary>查看完整返回记录</summary>
        <EvidenceView :data="output" />
      </details>
    </template>
  </section>
</template>
<script setup lang="ts">
import EvidenceView from "./evidence-view.vue";
import { computed, ref } from "vue";
import { api, newKey } from "../archive/intake";
import { operations } from "./ledger";
import LedgerPages from "./ledger-pages.vue";
const props = defineProps<{
  bundle: { id: number; previous_id?: number; revision: number; sha256: string; status: string };
  edit: boolean;
  review: boolean;
}>();
const emit = defineEmits<{ changed: [] }>();
const { busy, error, perform } = operations();
const path = "/integration/standard-release-bundles/" + props.bundle.id;
const labels: Record<string, string> = {
  submit: "提交复核",
  withdraw: "撤回",
  approve: "批准",
  return: "退回",
};
const actions = computed(() =>
  props.bundle.status === "pending_review"
    ? [...(props.edit ? ["withdraw"] : []), ...(props.review ? ["approve", "return"] : [])]
    : props.edit && ["draft", "returned"].includes(props.bundle.status)
      ? ["submit"]
      : []
);
const reason = ref(""),
  evidence = ref(""),
  baseline = ref<number | undefined>(props.bundle.previous_id);
const mode = ref(""),
  offset = ref(0);
type Page = { items: object[]; has_more: boolean; total: number };
const output = ref<
  Partial<Page> & {
    changes?: Page;
    impact?: unknown;
    reason?: string;
    basis?: string;
    comparable?: boolean;
  }
>();
function list(section: string, start = 0) {
  return perform(async () => {
    output.value = undefined;
    mode.value = section;
    offset.value = start;
    const params =
      section === "compare" ? { offset: start, baseline_id: baseline.value } : { offset: start };
    output.value = await api(path + "/" + section, { params });
  });
}
let requestKey = "",
  fingerprint = "";
function act(action: string) {
  return perform(async () => {
    const data = {
      action,
      revision: props.bundle.revision,
      bundle_sha256: props.bundle.sha256,
      reason: reason.value,
      evidence_ref: evidence.value || null,
    };
    if (fingerprint !== JSON.stringify(data)) {
      fingerprint = JSON.stringify(data);
      requestKey = newKey();
    }
    await api(path + "/review-actions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": requestKey },
    });
    emit("changed");
  });
}
</script>
<style scoped>
.bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 16px 0;
}
pre {
  white-space: pre-wrap;
  max-height: 360px;
  overflow: auto;
}
</style>
