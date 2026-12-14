<template>
  <details>
    <summary>院端与省标指标对账</summary>
    <MetricExamples selectable @select="useExample" />
    <ElButton @click="loadFields" :loading="busy">读取本批次可选字段</ElButton>
    <p v-if="choices">
      目标表 {{ choices.table }} · 院端 {{ choices.hospital.length }} 个字段 · 省标
      {{ choices.standard.length }} 个字段
    </p>
    <ElForm label-position="top" :disabled="busy" @submit.prevent="compare">
      <ElFormItem label="指标名称"><ElInput v-model.trim="definition.name" /></ElFormItem>
      <ElFormItem label="目标表标识（可选）"
        ><ElInput v-model.trim="definition.table" placeholder="默认使用当前批次的目标表"
      /></ElFormItem>
      <ElSwitch
        :model-value="!!definition.hospital.denominator"
        active-text="按分子、分母计算比率"
        inactive-text="单值"
        @change="toggleRatio"
      />
      <template v-if="definition.hospital.denominator">
        <ElFormItem label="比率倍率"
          ><ElSelect v-model="definition.ratio_scale"
            ><ElOption
              v-for="(label, key) in scales"
              :key="key"
              :value="key"
              :label="label" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="小数位数"
          ><ElInputNumber v-model="definition.precision" :min="0" :max="6" :precision="0"
        /></ElFormItem>
      </template>
      <p>
        医院侧使用原采集字段，省标侧使用目标字段标识。同一值集内任一值命中即可，不同条件需同时满足。
      </p>
      <div class="metric-sides">
        <section v-for="(label, key) in sides" :key="key">
          <h4>{{ label }}</h4>
          <MetricTerm
            :options="choices?.[key]"
            v-model="definition[key].numerator"
            :title="definition[key].denominator ? '分子' : '汇总'"
          />
          <MetricTerm
            :options="choices?.[key]"
            v-if="definition[key].denominator"
            v-model="definition[key].denominator!"
            title="分母"
          />
        </section>
      </div>
      <ElFormItem label="追加同范围入库批次">
        <ElSelect
          v-model="additional"
          multiple
          filterable
          allow-create
          default-first-option
          :multiple-limit="4"
          placeholder="选择批次或输入批次编号"
        >
          <ElOption
            v-for="batch in candidates"
            :key="batch.id"
            :value="String(batch.id)"
            :label="'#' + batch.id + ' · ' + batch.business_on"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="按批次业务日分组">
        <ElSelect v-model="periodGrain" aria-label="按批次业务日分组">
          <ElOption value="" label="仅看整体汇总" />
          <ElOption value="day" label="按日汇总" />
          <ElOption value="month" label="按月汇总" />
        </ElSelect>
      </ElFormItem>
      <ElButton type="primary" native-type="submit" :loading="busy">按批次对账</ElButton>
    </ElForm>
    <p v-if="error" role="alert">{{ error }}</p>
    <section v-if="result">
      <ul v-if="result.batches">
        <li v-for="batch in result.batches" :key="batch.id">
          批次 #{{ batch.id }} · {{ batch.business_on }} · {{ batch.rows_checked }} 行
        </li>
      </ul>
      <h4>{{ result.name }} · 已核对 {{ result.rows_checked }} 行</h4>
      <p v-if="!result.comparable">指标不可比，请按下方提示核对。</p>
      <p v-else-if="result.finding_count === 0">两侧逐行贡献一致。</p>
      <template v-for="(label, key) in sides" :key="key">
        <p v-if="result[key].denominator === '0'">{{ label }}分母为零，比率不可用。</p>
        <p v-if="result[key].incomplete_numerator || result[key].incomplete_denominator">
          {{ label }}输入不可用 · 分子 {{ result[key].incomplete_numerator }} 行
          <span v-if="result[key].incomplete_denominator != null">
            · 分母 {{ result[key].incomplete_denominator }} 行</span
          >
        </p>
      </template>
      <ElTable :data="comparison">
        <ElTableColumn prop="side" label="统计来源" />
        <ElTableColumn prop="numerator" label="分子" />
        <ElTableColumn prop="denominator" label="分母" />
        <ElTableColumn prop="value" :label="result.unit ? `指标值（${result.unit}）` : '指标值'" />
      </ElTable>
      <ElTable v-if="result.periods?.length" :data="result.periods">
        <ElTableColumn prop="period" label="统计期间" />
        <ElTableColumn prop="rows" label="核对行数" />
        <ElTableColumn label="院端分子 / 分母">
          <template #default="{ row }"
            >{{ row.hospital.numerator ?? "—" }} / {{ row.hospital.denominator ?? "—" }}</template
          >
        </ElTableColumn>
        <ElTableColumn label="省标分子 / 分母">
          <template #default="{ row }"
            >{{ row.standard.numerator ?? "—" }} / {{ row.standard.denominator ?? "—" }}</template
          >
        </ElTableColumn>
        <ElTableColumn prop="hospital.value" label="院端结果" />
        <ElTableColumn prop="standard.value" label="省标结果" />
        <ElTableColumn label="差值">
          <template #default="{ row }">{{
            row.comparable ? row.difference.value : "不可比"
          }}</template>
        </ElTableColumn>
      </ElTable>
      <p v-if="result.finding_count">
        发现 {{ result.finding_count }} 项逐行差异或不可用输入
        <span v-if="result.truncated && !result.details">，仅展示前 100 项</span>。
      </p>
      <ElTable v-if="observations.length" :data="observations">
        <ElTableColumn label="影响范围">
          <template #default="{ row }"
            >{{ row.part === "numerator" ? "分子" : "分母" }} ·
            {{
              row.side === "both"
                ? "两侧"
                : row.side === "hospital"
                  ? sides.hospital
                  : sides.standard
            }}</template
          >
        </ElTableColumn>
        <ElTableColumn label="异常线索">
          <template #default="{ row }">{{ reasons[row.code] }}</template>
        </ElTableColumn>
        <ElTableColumn prop="count" label="影响行数" />
        <ElTableColumn label="建议核对">
          <template #default="{ row }">{{ investigation[row.code] }}</template>
        </ElTableColumn>
      </ElTable>
      <ul v-if="codeFilterIssues.length">
        <li v-for="(item, index) in codeFilterIssues" :key="index">
          {{ item.part === "numerator" ? "分子" : "分母" }} · {{ item.hospital_field }} →
          {{ item.standard_field }} · 院端筛选码未映射 {{ item.unmapped_local_filter_codes }} 个 ·
          省标筛选缺少 {{ item.mapped_codes_missing_on_standard_side }} 个映射结果 · 省标筛选多出
          {{ item.extra_standard_filter_codes }} 个编码 · 另有
          {{ item.other_local_codes_matching_standard_filter }} 个院端编码命中省标筛选
        </li>
      </ul>
      <div v-if="result.finding_count" class="diagnostic-filters">
        <ElSelect v-model="part" aria-label="差异位置">
          <ElOption label="全部位置" value="all" />
          <ElOption label="分子" value="numerator" /><ElOption label="分母" value="denominator" />
        </ElSelect>
        <ElSelect v-model="kind" aria-label="差异类型">
          <ElOption label="全部类型" value="all" />
          <ElOption
            v-for="k in ['invalid_input', 'inclusion_changed', 'contribution_changed']"
            :key="k"
            :value="k"
            :label="reasons[k] + '（' + (result.groups?.[k] ?? 0) + '）'"
          />
        </ElSelect>
        <ElInput v-model.trim="field" clearable placeholder="搜索原因字段或原批次行号" />
        <ElPagination
          v-model:current-page="page"
          :page-size="20"
          :total="filtered.length"
          layout="total,prev,pager,next"
          :pager-count="5"
        />
      </div>
      <ElTable
        v-if="result.finding_count"
        :data="visible"
        max-height="420"
        empty-text="当前筛选没有匹配的差异"
      >
        <ElTableColumn v-if="result.batches" prop="batch_id" label="入库批次" width="100" />
        <ElTableColumn prop="row" label="原批次行号" width="100" />
        <ElTableColumn label="差异位置" min-width="150">
          <template #default="{ row }">
            {{ row.part === "numerator" ? "分子" : "分母" }} · {{ reasons[row.kind] }}
          </template>
        </ElTableColumn>
        <ElTableColumn label="医院侧 / 省标侧" min-width="175">
          <template #default="{ row }">
            <div>
              院端 · {{ reasons[row.hospital_status] }} {{ row.hospital_causes?.join("、") }}
            </div>
            <div>
              省标 · {{ reasons[row.standard_status] }} {{ row.standard_causes?.join("、") }}
            </div>
          </template>
        </ElTableColumn>
        <ElTableColumn label="字段与当前映射" min-width="220">
          <template #default="{ row }">
            <div>{{ row.hospital_fields.join("、") }} → {{ row.standard_fields.join("、") }}</div>
            <div v-for="rule in row.mapping" :key="rule.target">
              {{ rule.target }} · {{ rule.operation }} · {{ rule.sources.join("、") }}
            </div>
          </template>
        </ElTableColumn>
      </ElTable>
      <details>
        <summary>对账证据</summary>
        <p>结果摘要 {{ result.sha256 }}</p>
        <p>试算口径摘要 {{ result.definition_sha256 }}</p>
        <p>映射版本 #{{ result.mapping_id }}</p>
      </details>
    </section>
  </details>
</template>

<script setup lang="ts">
import { FormIssue } from "./ledger";
import MetricTerm from "./metric-term.vue";
import { definitionData, sides, type Definition } from "./metric-definition";
import { computed, ref, watch } from "vue";
import { scales } from "../metric/types";
import MetricExamples from "./metric-examples.vue";
import { api } from "../archive/intake";

type Context = {
  hospital_fields: string[];
  standard_fields: string[];
  mapping: { target: string; operation: string; sources: string[] }[];
};
type Detail = {
  batch_id?: number;
  row: number;
  part: string;
  kind: string;
  hospital_status: string;
  standard_status: string;
  hospital_causes?: string[];
  standard_causes?: string[];
};
type Totals = {
  incomplete_numerator?: number;
  incomplete_denominator?: number | null;
  numerator: string | null;
  denominator: string | null;
  value: string | null;
};
type Batch = { id: number; business_on: string };
type CheckResult = {
  batches?: (Batch & { rows_checked: number })[];
  periods?: {
    period: string;
    rows: number;
    comparable: boolean;
    hospital: Totals;
    standard: Totals;
    difference: Totals;
  }[];
  diagnostics?: {
    part: string;
    side: "hospital" | "standard" | "both";
    code: string;
    count: number;
    hospital_field?: string;
  }[];
  name: string;
  comparable: boolean;
  unit?: string;
  hospital: Totals;
  standard: Totals;
  difference: Totals;
  rows_checked: number;
  finding_count: number;
  truncated: boolean;
  sha256: string;
  definition_sha256: string;
  mapping_id: number;
  code_filter_checks: {
    part: string;
    hospital_field: string;
    standard_field: string;
    unmapped_local_filter_codes: number;
    mapped_codes_missing_on_standard_side: number;
    extra_standard_filter_codes: number;
    other_local_codes_matching_standard_filter: number;
  }[];
  groups?: Record<string, number>;
  contexts?: Record<string, Context>;
  details?: Detail[];
  findings: (Detail & Context)[];
};
const props = defineProps<{ batchId: number; candidates?: Batch[] }>();
const additional = ref<string[]>([]);
const periodGrain = ref<"" | "day" | "month">("");
const definition = ref<Definition>({
  name: "批次记录数",
  hospital: { numerator: {} },
  standard: { numerator: {} },
});
function useExample(example: Definition) {
  if (!busy.value) definition.value = { precision: 2, ...JSON.parse(JSON.stringify(example)) };
}
function toggleRatio(v: unknown) {
  for (const side of [definition.value.hospital, definition.value.standard]) {
    if (v) side.denominator = {};
    else delete side.denominator;
  }
  if (v) {
    definition.value.ratio_scale ??= "percent";
    definition.value.precision ??= 2;
  }
}
type Options = {
  table: string;
  hospital: { key: string }[];
  standard: { key: string; title: string }[];
};
const choices = ref<Options>();
async function loadFields() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const data = await api<{ table: string; hospital: string[]; standard: Options["standard"] }>(
      "/integration/standard-warehouse/batches/" + props.batchId + "/metric-fields"
    );
    choices.value = { ...data, hospital: data.hospital.map((key) => ({ key })) };
  } catch {
    error.value = "未能核验本批次字段，请核对权限、源快照和映射版本。";
  } finally {
    busy.value = false;
  }
}
const result = ref<CheckResult>();
const page = ref(1),
  kind = ref("all"),
  part = ref("all"),
  field = ref("");
watch(result, () => {
  page.value = 1;
  kind.value = part.value = "all";
  field.value = "";
});
watch([kind, part, field], () => {
  page.value = 1;
});
const filtered = computed(() => {
  const rows = result.value?.details ?? result.value?.findings ?? [];
  const query = field.value.toLowerCase();
  return rows.filter(
    (r) =>
      (kind.value === "all" || r.kind === kind.value) &&
      (part.value === "all" || r.part === part.value) &&
      (!query ||
        String(r.row) === query ||
        [...(r.hospital_causes ?? []), ...(r.standard_causes ?? [])].some((f) =>
          f.toLowerCase().includes(query)
        ))
  );
});
const visible = computed(() =>
  filtered.value
    .slice((page.value - 1) * 20, page.value * 20)
    .map((r) => ({ ...result.value?.contexts?.[r.part], ...r }))
);
const error = ref("");
const busy = ref(false);
const reasons: Record<string, string> = {
  included: "纳入",
  excluded: "排除",
  inclusion_changed: "纳排变化",
  contribution_changed: "贡献值变化",
  invalid_input: "输入不可用",
  missing_filter_input: "缺少筛选值",
  invalid_range_input: "区间筛选数值无效",
  invalid_sum_input: "求和值无效",
};
const investigation: Record<string, string> = {
  missing_filter_input: "核对采集范围、源值缺失、映射取值及空值处理。",
  invalid_range_input: "核对字段数值类型、单位及区间边界。",
  invalid_sum_input: "核对求和列、精度及金额等字段的转换规则。",
  inclusion_changed: "对照两侧筛选规则、编码映射及原批次行号。",
  contribution_changed: "检查求和源字段、单位及目标字段转换。",
};
const observations = computed(
  () => result.value?.diagnostics?.filter((item) => !item.hospital_field) ?? []
);
const comparison = computed(() =>
  result.value
    ? [
        { side: "医院原始数据", ...result.value.hospital },
        { side: "省标转换数据", ...result.value.standard },
        { side: "差值（省标减医院）", ...result.value.difference },
      ]
    : []
);
const codeFilterIssues = computed(
  () =>
    result.value?.code_filter_checks.filter(
      (item) =>
        item.unmapped_local_filter_codes ||
        item.mapped_codes_missing_on_standard_side ||
        item.extra_standard_filter_codes ||
        item.other_local_codes_matching_standard_filter
    ) ?? []
);
watch(
  [definition, additional, periodGrain],
  () => {
    result.value = undefined;
    error.value = "";
  },
  { deep: true }
);

async function compare() {
  if (busy.value) return;
  busy.value = true;
  result.value = undefined;
  error.value = "";
  try {
    const data = definitionData(definition.value);
    const batchIds = additional.value.map((value) => Number(value));
    if (
      additional.value.some((value) => !/^[1-9][0-9]*$/.test(value)) ||
      batchIds.some((id) => !Number.isSafeInteger(id) || id === props.batchId) ||
      new Set(batchIds).size !== batchIds.length
    )
      throw new FormIssue("请输入互不相同的有效批次编号，当前批次已自动计入。");
    if (choices.value) {
      if (data.table && data.table !== choices.value.table)
        throw new FormIssue("目标表与当前批次不一致。");
      for (const key of ["hospital", "standard"] as const) {
        const allowed = new Set(choices.value[key].map((o) => o.key));
        for (const t of [data[key].numerator, data[key].denominator]) {
          if (!t) continue;
          for (const f of [
            t.field,
            ...(t.filters ?? []).map((o) => o.field),
            ...(t.ranges ?? []).map((o) => o.field),
          ])
            if (f && !allowed.has(f))
              throw new FormIssue(sides[key] + "中缺少字段 " + f + "，请重新选择。");
        }
      }
    }
    result.value = await api<CheckResult>(
      "/integration/standard-warehouse/batches/" + props.batchId + "/metric-check",
      {
        method: "post",
        data: {
          ...data,
          ...(batchIds.length ? { additional_batch_ids: batchIds } : {}),
          ...(periodGrain.value ? { period_grain: periodGrain.value } : {}),
        },
        timeout: 90_000,
      }
    );
  } catch (cause) {
    error.value = cause instanceof FormIssue ? cause.message : "对账失败，请核对口径与批次证据。";
  } finally {
    busy.value = false;
  }
}
</script>

<style scoped>
.diagnostic-filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.diagnostic-filters :is(.el-select, .el-input) {
  width: 220px;
}
.metric-sides {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(350px, 100%), 1fr));
  gap: 12px;
}
</style>
