<template>
  <section v-loading="busy" class="trial-panel">
    <ElForm :disabled="busy" label-position="top" @submit.prevent="submit">
      <div class="trial-grid">
        <ElFormItem label="对照发布组合">
          <ElSelect v-model="current" clearable @change="chooseBundle">
            <ElOption
              v-for="item in bundles"
              :key="item.id"
              :value="item.id"
              :label="bundleName(item)"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="基准发布组合">
          <ElSelect v-model="baseline" clearable placeholder="默认前一版">
            <ElOption
              v-for="item in compatible"
              :key="item.id"
              :value="item.id"
              :label="bundleName(item)"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem label="试算内容">
          <ElSelect v-model="kind">
            <ElOption value="conversion" label="字段转换" />
            <ElOption value="metric" label="指标口径" />
          </ElSelect>
        </ElFormItem>
        <template v-if="kind === 'conversion'">
          <ElFormItem label="源接口编号">
            <ElInputNumber v-model="sourceId" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="目标表稳定标识">
            <ElInput v-model="table" maxlength="120" />
          </ElFormItem>
          <ElFormItem label="业务适用日期">
            <ElDatePicker v-model="on" value-format="YYYY-MM-DD" />
          </ElFormItem>
        </template>
        <ElFormItem v-else label="指标编号">
          <ElInputNumber v-model="metricId" :min="1" :precision="0" :controls="false" />
        </ElFormItem>
        <ElFormItem :label="kind === 'conversion' ? '基准质控运行编号' : '基准指标运行编号'">
          <ElInputNumber v-model="before" :min="1" :precision="0" :controls="false" />
        </ElFormItem>
        <ElFormItem :label="kind === 'conversion' ? '对照质控运行编号' : '对照指标运行编号'">
          <ElInputNumber v-model="after" :min="1" :precision="0" :controls="false" />
        </ElFormItem>
      </div>
      <ElFormItem label="试算原因">
        <ElInput v-model="reason" maxlength="250" />
      </ElFormItem>
      <div class="trial-actions">
        <ElButton type="primary" native-type="submit" :disabled="!valid || busy">开始试算</ElButton>
        <ElButton v-if="moreBundles" :disabled="busy" @click="loadBundles">更多组合</ElButton>
        <ElButton v-if="current" :disabled="busy" @click="loadHistory(0)">查看试算记录</ElButton>
      </div>
    </ElForm>
    <p v-if="failed" role="alert">操作未完成，请核对编号、权限及服务状态后重试。</p>
    <section v-if="showHistory">
      <h3>我的试算记录</h3>
      <p v-if="!history.length">本页暂无试算记录。</p>
      <ul class="trial-history">
        <li v-for="row in history" :key="row.id">
          <ElButton link type="primary" :disabled="busy" @click="open(row.id)">
            #{{ row.id }} · {{ displayTime(row.created_at) }}
          </ElButton>
        </li>
      </ul>
      <div v-if="historyOffset || moreHistory" class="trial-actions">
        <ElButton :disabled="!historyOffset || busy" @click="loadHistory(historyOffset - 50)"
          >上一页</ElButton
        >
        <ElButton :disabled="!moreHistory || busy" @click="loadHistory(historyOffset + 50)"
          >下一页</ElButton
        >
      </div>
    </section>
    <section v-if="result">
      <h3>试算 #{{ result.id }}</h3>
      <p>
        {{ bases[result.evidence.basis || ""] || "待核对" }} ·
        {{ result.evidence.comparable ? "可比较" : "不可比较" }}
      </p>
      <div class="trial-grid">
        <div v-for="side in sides" :key="side.label">
          <h4>{{ side.label }}组合 #{{ side.data.bundle_id }}</h4>
          <p v-if="side.data.input">
            批次 #{{ side.data.input.batch_id }} · 运行 #{{ side.data.input.run_id }}
          </p>
          <template v-if="side.data.result">
            <p>{{ side.data.result.value ?? "无数值" }} {{ side.data.result.unit }}</p>
            <p>
              分子 {{ side.data.result.numerator }} · 分母
              {{ side.data.result.denominator ?? "不适用" }}
            </p>
          </template>
          <template v-if="side.data.conversion">
            <p>
              成功 {{ side.data.conversion.accepted }} 行 · 拒绝
              {{ side.data.conversion.rejected.length }} 行
            </p>
            <details v-if="side.data.conversion.rejected.length">
              <summary>转换异常</summary>
              <ul>
                <li v-for="row in side.data.conversion.rejected" :key="row.row">
                  第 {{ row.row }} 行，{{
                    row.errors
                      .map((entry) => (entry.field ? entry.field + " · " + entry.code : entry.code))
                      .join("、")
                  }}
                </li>
              </ul>
            </details>
          </template>
        </div>
      </div>
      <template v-if="result.evidence.delta">
        <p v-if="result.evidence.kind === 'metric'">
          数值变化 {{ result.evidence.delta.value ?? "无数值" }} · 分子变化
          {{ result.evidence.delta.numerator }} · 分母变化
          {{ result.evidence.delta.denominator ?? "不适用" }}
        </p>
        <template v-else>
          <p>
            {{
              result.evidence.delta.matching === "source_ordinal"
                ? "按同一快照的行号匹配"
                : "按目标主键匹配"
            }}
            <span v-for="(count, key) in result.evidence.delta.counts" :key="key">
              · {{ changeLabels[key] || key }} {{ count }} 行
            </span>
          </p>
          <ElTable
            v-if="result.evidence.delta.items?.length"
            :data="result.evidence.delta.items"
            max-height="320"
          >
            <ElTableColumn label="差异" min-width="120">
              <template #default="{ row }">{{ changeLabels[row.kind] || row.kind }}</template>
            </ElTableColumn>
            <ElTableColumn prop="before_row" label="基准行" width="85" />
            <ElTableColumn prop="after_row" label="对照行" width="85" />
            <ElTableColumn label="变化字段" min-width="180">
              <template #default="{ row }">{{ row.changed_fields.join("、") || "—" }}</template>
            </ElTableColumn>
          </ElTable>
        </template>
      </template>
      <ul v-if="result.evidence.issues.length">
        <li v-for="(item, index) in result.evidence.issues" :key="index">
          {{ item.side === "before" ? "基准侧 · " : item.side === "after" ? "对照侧 · " : "" }}
          {{ issues[item.code] || item.code }}
          <span v-if="item.fields?.length">（{{ item.fields.join("、") }}）</span>
        </li>
      </ul>
      <p v-if="result.evidence.kind === 'metric'">
        基于已审核的汇总输入，源记录的纳排变化需用明细核对。
      </p>
      <details>
        <summary>固定版本、输入摘要和执行环境</summary>
        <EvidenceView :data="provenance" />
      </details>
      <div class="trial-actions">
        <ElButton :disabled="busy" @click="replay">复现校验</ElButton>
        <span v-if="replayCheck" role="status">{{
          replayLabels[replayCheck.status] || replayCheck.status
        }}</span>
      </div>
      <ul v-if="replayCheck?.issues?.length">
        <li v-for="(item, index) in replayCheck.issues" :key="index">
          {{ issues[item.code] || item.code }}
        </li>
      </ul>
    </section>
  </section>
</template>

<script setup lang="ts">
import EvidenceView from "./evidence-view.vue";
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";

type Bundle = { id: number; dataset_id: number; scope_code: string; code: string; version: string };
type HistoryItem = { id: number; created_at: string };
type Page<T> = { items: T[]; has_more: boolean };
type Kind = "conversion" | "metric";
type ReplayCheck = { status: string; issues?: { code: string }[] };
type Side = {
  bundle_id: number;
  bundle_sha256: string;
  input?: { batch_id: number; run_id: number; sha256: string };
  components?: Record<string, unknown>;
  result?: { value: string | null; unit: string; numerator: number; denominator: number | null };
  conversion?: {
    accepted: number;
    rejected: { row: number; errors: { field: string | null; code: string }[] }[];
  };
};
type Trial = {
  id: number;
  sha256: string;
  evidence: {
    kind: Kind;
    basis: string | null;
    comparable: boolean;
    before: Side;
    after: Side;
    issues: { code: string; side?: string; fields?: string[] }[];
    environment: unknown;
    delta?: {
      value?: string | null;
      numerator?: number;
      denominator?: number | null;
      matching?: string;
      counts?: Record<string, number>;
      items?: {
        kind: string;
        before_row: number | null;
        after_row: number | null;
        changed_fields: string[];
      }[];
    };
  };
};

const path = "/integration/standard-release-bundles";
const bundles = ref<Bundle[]>([]);
const moreBundles = ref(false);
const current = ref<number>();
const baseline = ref<number>();
const kind = ref<Kind>("conversion");
const sourceId = ref<number>();
const table = ref("");
const on = ref("");
const metricId = ref<number>();
const before = ref<number>();
const after = ref<number>();
const reason = ref("");
const busy = ref(false);
const failed = ref(false);
const showHistory = ref(false);
const history = ref<HistoryItem[]>([]);
const historyOffset = ref(0);
const moreHistory = ref(false);
const result = ref<Trial>();
const replayCheck = ref<ReplayCheck>();
let pending: { body: string; key: string } | undefined;

const bases: Record<string, string> = {
  rule_change: "固定快照对比版本",
  data_change: "固定版本对比快照",
  mixed_changes: "版本和快照均有变化",
  reproduction: "相同版本及快照",
};
const changeLabels: Record<string, string> = {
  changed: "字段值有变化",
  only_before: "仅基准侧",
  only_after: "仅对照侧",
  unchanged: "一致",
  conversion_rejected: "转换异常待核对",
};
const issues: Record<string, string> = {
  scope_mismatch: "两个组合的数据集或适用范围不同。",
  mapping_missing: "发布组合缺少所选源接口和目标表的映射。",
  outside_business_period: "数据日期超出组合适用期间。",
  source_revision_mismatch: "采集批次的接口修订与组合的映射不一致。",
  missing_source_fields: "冻结快照缺少映射所需源字段。",
  snapshot_evidence_unavailable: "采集批次未提交或缺少快照摘要。",
  staging_configuration_unavailable: "历史暂存配置不可用。",
  original_staging_binding_unavailable: "历史采集模板或暂存环境不可用。",
  quality_snapshot_unavailable: "无法读取暂存快照。",
  snapshot_row_limit: "暂存快照超过 100 行的本地试算上限。",
  snapshot_digest_mismatch: "暂存快照与历史摘要不一致。",
  snapshot_identity_mismatch: "同一批次的质控快照摘要不一致。",
  conversion_output_limit: "转换结果超过本地试算容量。",
  rejected_records_require_review: "部分源记录转换失败，请核对所列异常后再解释单侧差异。",
  matching_key_unavailable: "没有可用于跨快照匹配的共同目标主键。",
  target_grain_changed: "目标表的记录粒度不同，需核对拆分或合并关系。",
  aggregate_inputs_changed: "口径改变了汇总输入定义，需要按新定义准备源记录。",
  metric_basis_incomparable: "指标绑定、纳排定义或计量单位不同。",
  metric_period_incomparable: "统计期间或时区不同。",
  metric_organisation_mapping_changed: "历史组织映射不同。",
  metric_result_protected: "数值受小样本规则保护。",
  metric_snapshot_invalid: "指标快照无法核验。",
  metric_caliber_or_source_unavailable: "发布组合缺少指标口径，或所选指标运行尚未成功。",
  manifest_mismatch: "冻结发布清单无法核验。",
  missing_components: "部分冻结组件缺失或摘要无法核验。",
};
const replayLabels: Record<string, string> = {
  matched: "复现结果与历史摘要一致",
  different: "复现结果与历史摘要不同",
  environment_changed: "执行环境已变化",
  unavailable: "缺少可用于复现的条件",
};
const compatible = computed(() => {
  const selected = bundles.value.find((item) => item.id === current.value);
  return selected
    ? bundles.value.filter(
        (item) => item.dataset_id === selected.dataset_id && item.scope_code === selected.scope_code
      )
    : [];
});
const valid = computed(
  () =>
    !!(
      current.value &&
      before.value &&
      after.value &&
      reason.value.trim() &&
      (kind.value === "metric" ? metricId.value : sourceId.value && table.value.trim() && on.value)
    )
);
const sides = computed(() =>
  result.value
    ? [
        { label: "基准", data: result.value.evidence.before },
        { label: "对照", data: result.value.evidence.after },
      ]
    : []
);
const provenance = computed(() => {
  if (!result.value) return "";
  const { before: left, after: right, environment } = result.value.evidence;
  const pin = (side: Side) => ({
    bundle_sha256: side.bundle_sha256,
    components: side.components,
    input: side.input,
  });
  return { before: pin(left), after: pin(right), environment, sha256: result.value.sha256 };
});

function bundleName(item: Bundle) {
  return item.code + " · " + item.version + " · #" + item.id;
}

function displayTime(value: string) {
  return new Date(value).toLocaleString("zh-CN");
}

async function perform(task: () => Promise<void>) {
  busy.value = true;
  failed.value = false;
  try {
    await task();
  } catch {
    failed.value = true;
  } finally {
    busy.value = false;
  }
}

function chooseBundle() {
  baseline.value = undefined;
  result.value = undefined;
  replayCheck.value = undefined;
  showHistory.value = false;
}

function loadBundles() {
  return perform(async () => {
    const page = await api<Page<Bundle>>(path, { params: { offset: bundles.value.length } });
    bundles.value.push(...page.items);
    moreBundles.value = page.has_more;
  });
}

function trialPath() {
  return path + "/" + current.value + "/trials";
}

function loadHistory(offset: number) {
  return perform(async () => {
    const page = await api<Page<HistoryItem>>(trialPath(), { params: { offset } });
    history.value = page.items;
    historyOffset.value = offset;
    moreHistory.value = page.has_more;
    showHistory.value = true;
  });
}

function open(id: number) {
  return perform(async () => {
    replayCheck.value = undefined;
    result.value = await api<Trial>(trialPath() + "/" + id);
  });
}

function submit() {
  if (!valid.value || busy.value) return;
  const common = {
    kind: kind.value,
    reason: reason.value.trim(),
    baseline_id: baseline.value ?? null,
  };
  const data =
    kind.value === "conversion"
      ? {
          ...common,
          source_id: sourceId.value,
          table_key: table.value.trim(),
          on: on.value,
          before_quality_id: before.value,
          after_quality_id: after.value,
        }
      : {
          ...common,
          metric_id: metricId.value,
          before_run_id: before.value,
          after_run_id: after.value,
        };
  const body = JSON.stringify([current.value, data]);
  if (pending?.body !== body) pending = { body, key: newKey() };
  const key = pending.key;
  return perform(async () => {
    replayCheck.value = undefined;
    result.value = await api<Trial>(trialPath(), {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
      timeout: 90_000,
    });
    showHistory.value = false;
    pending = undefined;
  });
}

function replay() {
  if (!result.value) return;
  const url = trialPath() + "/" + result.value.id + "/replay";
  return perform(async () => {
    replayCheck.value = undefined;
    replayCheck.value = await api<ReplayCheck>(url, { method: "post", timeout: 90_000 });
  });
}

onMounted(loadBundles);
</script>

<style scoped>
.trial-panel {
  display: grid;
  gap: 16px;
}

.trial-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
  gap: 0 16px;
}

.trial-grid :deep(.el-input-number),
.trial-grid :deep(.el-date-editor) {
  width: 100%;
}

.trial-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 12px;
}

.trial-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.trial-history {
  padding-inline-start: 18px;
}

.trial-panel pre {
  max-height: 240px;
  padding: 8px;
  overflow: auto;
  border: 1px solid var(--el-border-color-light);
}
</style>
