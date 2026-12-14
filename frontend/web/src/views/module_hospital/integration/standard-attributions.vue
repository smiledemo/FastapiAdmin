<template>
  <section v-loading="busy" class="attributions">
    <h4>差异归因</h4>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="hints?.items.length">勾选同一原因涉及的差异，登记证据后由另一名复核员确认。</p>
    <ElCheckboxGroup v-if="hints" v-model="selected" :disabled="busy" class="attribution-hints">
      <div v-for="item in hints.items" :key="item.finding_no" class="attribution-item">
        <ElCheckbox :value="item.finding_no" :disabled="!!item.active_attribution_id">
          #{{ item.finding_no }} · {{ findingLabels[item.kind] }}
        </ElCheckbox>
        <p v-if="item.active_attribution_id">归因记录 #{{ item.active_attribution_id }}</p>
        <p>
          院端 {{ positions(item.hospital_rows) }} · 省端 {{ positions(item.province_rows) }}
          <span v-if="item.fields.length"> · {{ item.fields.join("、") }}</span>
        </p>
        <p>{{ steps[item.rule.next_step] }}</p>
        <p v-if="item.rule.verified_observations.length">
          已核验现象
          {{ item.rule.verified_observations.map((code) => observations[code]).join("、") }}
        </p>
        <p>
          待核原因 {{ item.rule.candidate_categories.map((code) => categories[code]).join("、") }}
        </p>
        <details v-if="item.explanations.length">
          <summary>同范围已审核的口径说明</summary>
          <p v-for="note in item.explanations" :key="note.id">
            #{{ note.id }} · {{ note.evidence_ref }} · {{ note.reason }}
          </p>
        </details>
      </div>
    </ElCheckboxGroup>
    <div v-if="hintOffset || hints?.has_more" class="attribution-actions">
      <ElButton :disabled="busy || !hintOffset" @click="loadHints(hintOffset - 50)"
        >上一页差异</ElButton
      >
      <ElButton :disabled="busy || !hints?.has_more" @click="loadHints(hintOffset + 50)"
        >下一页差异</ElButton
      >
    </div>

    <ElForm v-if="selected.length" label-position="top" :disabled="busy" @submit.prevent="submit">
      <div class="attribution-fields">
        <ElFormItem label="拟定原因">
          <ElSelect v-model="category">
            <ElOption
              v-for="(label, value) in categories"
              :key="value"
              :label="label"
              :value="value"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="证据编号">
          <ElInput v-model="evidence" maxlength="120" />
        </ElFormItem>
        <template v-if="category === 'reasonable_caliber'">
          <ElFormItem label="说明适用起日">
            <ElDatePicker v-model="from" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem label="说明适用止日（可选）">
            <ElDatePicker v-model="until" value-format="YYYY-MM-DD" />
          </ElFormItem>
        </template>
      </div>
      <ElFormItem label="原因及证据说明"><ElInput v-model="reason" maxlength="250" /></ElFormItem>
      <div class="attribution-actions">
        <ElButton type="primary" native-type="submit" :disabled="!canSubmit || busy"
          >提交归因审核</ElButton
        >
        <span>已选 {{ selected.length }} 项，每次最多 50 项</span>
      </div>
    </ElForm>

    <div class="attribution-actions">
      <h4>归因与审核记录</h4>
      <ElButton :disabled="busy" @click="loadCases(0)">刷新记录</ElButton>
    </div>
    <p v-if="cases && !cases.items.length">暂无归因记录。</p>
    <article v-for="item in cases?.items" :key="item.id" class="attribution-item">
      <strong>#{{ item.id }} · {{ categories[item.category] }} · {{ states[item.status] }}</strong>
      <p>
        差异 {{ item.finding_nos.map((no) => "#" + no).join("、") }} · 凭据 {{ item.evidence_ref }}
      </p>
      <p>{{ item.reason }}</p>
      <p v-if="item.applies_from">
        说明适用期 {{ item.applies_from }} 至 {{ item.applies_until || "长期" }}
      </p>
      <p v-if="item.assessment.affected_metric_versions.length">
        关联指标版本
        {{
          item.assessment.affected_metric_versions
            .map(
              (metric) => "#" + metric.metric_definition_id + " / 版本 #" + metric.metric_version_id
            )
            .join("、")
        }}
      </p>
      <p v-if="item.review_note">审核说明 {{ item.review_note }}</p>
      <ElButton
        v-if="item.status === 'confirmed' && item.category !== 'reasonable_caliber'"
        :disabled="busy"
        @click="remediationId = item.id"
      >
        整改办理
      </ElButton>
      <div v-if="item.can_decide" class="attribution-actions">
        <ElButton type="primary" :disabled="busy" @click="decide(item, 'confirm')"
          >审核确认</ElButton
        >
        <ElButton :disabled="busy" @click="decide(item, 'return')">退回核对</ElButton>
      </div>
    </article>
    <div v-if="caseOffset || cases?.has_more" class="attribution-actions">
      <ElButton :disabled="busy || !caseOffset" @click="loadCases(caseOffset - 50)"
        >上一页归因</ElButton
      >
      <ElButton :disabled="busy || !cases?.has_more" @click="loadCases(caseOffset + 50)"
        >下一页归因</ElButton
      >
    </div>
    <ElDialog
      :model-value="!!remediationId"
      title="院省整改办理"
      width="min(940px, 96vw)"
      destroy-on-close
      @close="remediationId = undefined"
    >
      <StandardRemediation v-if="remediationId" :attribution-id="remediationId" />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { actionReason } from "../assessment/review-ui";
import { api, newKey } from "../archive/intake";
import StandardRemediation from "./standard-remediation.vue";

type Category =
  | "source_data"
  | "transformation"
  | "delay"
  | "submission_feedback"
  | "reasonable_caliber";
type Page<T> = { items: T[]; has_more: boolean };
type Hint = {
  finding_no: number;
  kind: string;
  active_attribution_id: number | null;
  hospital_rows: number[];
  province_rows: number[];
  fields: string[];
  rule: { verified_observations: string[]; candidate_categories: Category[]; next_step: string };
  explanations: { id: number; reason: string; evidence_ref: string }[];
};
type Case = {
  id: number;
  finding_nos: number[];
  category: Category;
  evidence_ref: string;
  reason: string;
  status: string;
  revision: number;
  can_decide: boolean;
  applies_from: string | null;
  applies_until: string | null;
  review_note: string | null;
  assessment: {
    affected_metric_versions: { metric_definition_id: number; metric_version_id: number }[];
  };
};

const props = defineProps<{ submissionId: number; runId: number }>();
const path = "/integration/standard-submissions/" + props.submissionId + "/matches/" + props.runId;
const busy = ref(false);
const error = ref("");
const hints = ref<Page<Hint> & { run_sha256: string }>();
const cases = ref<Page<Case>>();
const hintOffset = ref(0);
const caseOffset = ref(0);
const selected = ref<number[]>([]);
const remediationId = ref<number>();
const category = ref<Category>();
const reason = ref("");
const evidence = ref("");
const from = ref("");
const until = ref("");
const requestKeys = new Map<string, { data: string; key: string }>();

const categories: Record<Category, string> = {
  source_data: "源数据错误",
  transformation: "转换错误",
  delay: "延迟",
  submission_feedback: "报送与反馈差异",
  reasonable_caliber: "合理口径差异",
};
const findingLabels: Record<string, string> = {
  field_difference: "字段差异",
  key_conflict: "主键冲突",
  split_candidate: "疑似拆分",
  merge_candidate: "疑似合并",
  unmatchable: "无法匹配",
  hospital_only: "仅院端",
  province_only: "仅省端",
};
const observations: Record<string, string> = {
  duplicate_primary_key: "主键重复",
  invalid_primary_key: "主键缺失或无效",
  field_validation_failed: "字段校验失败",
  single_side_record: "仅单侧出现",
};
const steps: Record<string, string> = {
  compare_source_mapping_and_receipt: "核对差异字段、冻结映射和省端回执。",
  check_original_and_mapped_keys: "核对源主键和转换后的主键。",
  verify_key_and_grain: "核对主键定义、归组关系或记录粒度。",
  review_group_relationship: "核对疑似拆分或合并的业务关系。",
  check_cutoff_and_submission_scope: "核对截止批次、实际报送范围和省端反馈。",
};
const states: Record<string, string> = {
  pending: "待独立审核",
  confirmed: "已确认",
  returned: "已退回",
};
const canSubmit = computed(
  () =>
    !!(
      hints.value &&
      selected.value.length &&
      selected.value.length <= 50 &&
      category.value &&
      evidence.value.trim() &&
      reason.value.trim() &&
      (category.value !== "reasonable_caliber" ||
        (from.value && (!until.value || until.value >= from.value)))
    )
);

function positions(rows: number[]) {
  return rows.length
    ? rows.slice(0, 8).join("、") + (rows.length > 8 ? " 等 " + rows.length + " 行" : " 行")
    : "无记录";
}

function keyFor(operation: string, data: unknown) {
  const content = JSON.stringify(data);
  const previous = requestKeys.get(operation);
  if (previous?.data === content) return previous.key;
  const key = newKey();
  requestKeys.set(operation, { data: content, key });
  return key;
}
async function perform(message: string, task: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await task();
  } catch {
    error.value = message;
  } finally {
    busy.value = false;
  }
}
async function readHints(offset: number) {
  hints.value = await api<Page<Hint> & { run_sha256: string }>(path + "/attribution-hints", {
    params: { offset },
  });
  hintOffset.value = offset;
}
async function readCases(offset: number) {
  cases.value = await api<Page<Case>>(path + "/attributions", { params: { offset } });
  caseOffset.value = offset;
}
function loadHints(offset: number) {
  return perform("差异提示加载失败。", () => readHints(offset));
}
function loadCases(offset: number) {
  return perform("归因记录加载失败。", () => readCases(offset));
}
function submit() {
  if (!canSubmit.value || !hints.value) return;
  const data = {
    run_sha256: hints.value.run_sha256,
    finding_nos: [...selected.value].sort((a, b) => a - b),
    category: category.value,
    reason: reason.value.trim(),
    evidence_ref: evidence.value.trim(),
    applies_from: category.value === "reasonable_caliber" ? from.value : null,
    applies_until: category.value === "reasonable_caliber" ? until.value || null : null,
  };
  return perform("归因提交未完成，请核对差异状态及证据范围。", async () => {
    await api(path + "/attributions", {
      method: "post",
      data,
      headers: { "Idempotency-Key": keyFor("submit", data) },
    });
    selected.value = [];
    requestKeys.delete("submit");
    await readHints(hintOffset.value);
    await readCases(0);
  });
}
async function decide(item: Case, action: "confirm" | "return") {
  const note = await actionReason(
    action === "confirm" ? "确认差异归因" : "退回差异归因",
    "填写审核依据",
    250
  );
  if (!note) return;
  const data = { action, revision: item.revision, note };
  return perform("审核未完成，请刷新归因记录。", async () => {
    await api(path + "/attributions/" + item.id + "/decision", {
      method: "post",
      data,
      headers: { "Idempotency-Key": keyFor("review", [item.id, data]) },
    });
    requestKeys.delete("review");
    await readHints(hintOffset.value);
    await readCases(0);
  });
}
onMounted(() =>
  perform("归因工作区加载失败。", async () => {
    await readHints(0);
    await readCases(0);
  })
);
</script>

<style scoped>
.attributions,
.attribution-hints {
  display: grid;
  gap: 12px;
}

.attribution-item {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-light);
}

.attribution-item p {
  margin: 4px 0;
}

.attribution-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
  gap: 0 12px;
}

.attribution-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
}

.attribution-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
