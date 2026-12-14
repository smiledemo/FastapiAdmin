<template>
  <section v-loading="loading">
    <div class="actions">
      <ElSelect
        v-model="left"
        aria-label="基准运行"
        placeholder="选择基准运行"
        @change="result = undefined"
      >
        <ElOption v-for="item in options" :key="item.id" :value="item.id" :label="name(item)" />
      </ElSelect>
      <ElSelect
        v-model="right"
        aria-label="对照运行"
        placeholder="选择对照运行"
        @change="result = undefined"
      >
        <ElOption v-for="item in options" :key="item.id" :value="item.id" :label="name(item)" />
      </ElSelect>
      <ElButton v-if="more" @click="load(true)">更多运行</ElButton>
      <ElButton type="primary" :disabled="!left || !right || left === right" @click="compare"
        >生成对照</ElButton
      >
    </div>
    <p v-if="failed" role="alert">对照数据加载失败。</p>
    <template v-if="result">
      <p>{{ result.same_snapshot ? "两次运行使用同一快照。" : "两次运行使用不同快照。" }}</p>
      <div class="readings">
        <section v-for="item in [result.before, result.after]" :key="item.id">
          <strong>{{ name(item) }}</strong>
          <p>
            快照 #{{ item.snapshot_id }} · 批次 #{{ item.batch_id }} · 截止
            {{ item.parameters.cutoff }}
          </p>
          <p>{{ item.parameters.starts_on }} 至 {{ item.parameters.ends_on }}</p>
          <p v-if="item.result?.suppressed">数值受权限或小样本规则保护。</p>
          <p v-else-if="item.result">
            {{ item.result.value ?? "无结果" }} {{ item.result.unit }}
            <span v-if="item.result.denominator !== null">
              · {{ item.result.numerator }} / {{ item.result.denominator }}</span
            >
          </p>
        </section>
      </div>
      <p v-if="result.delta">
        变化量 {{ result.delta.value ?? "无结果" }} · 分子变化 {{ result.delta.numerator
        }}<span v-if="result.delta.denominator !== null">
          · 分母变化 {{ result.delta.denominator }}</span
        >
      </p>
      <ul v-else>
        <li v-for="reason in result.reasons" :key="reason">{{ limitations[reason] || reason }}</li>
      </ul>
      <h4>口径字段变化</h4>
      <p v-if="!result.rule_changes.length">两次运行的口径字段一致。</p>
      <ul v-else>
        <li v-for="row in result.rule_changes" :key="row.field">
          <strong>{{ fields[row.field] || row.field }}</strong>
          <p>{{ printable(row.before) }} → {{ printable(row.after) }}</p>
        </li>
      </ul>
    </template>
  </section>
</template>
<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import type { Page } from "./types";

const props = defineProps<{ path: string; baseId?: number }>();
type Item = {
  id: number;
  status: string;
  batch_id: number;
  snapshot_id: number;
  version_number: number;
  parameters: { starts_on: string; ends_on: string; cutoff: string };
  result: {
    numerator: number | null;
    denominator: number | null;
    value: string | null;
    unit: string;
    suppressed?: boolean;
  } | null;
};
type Comparison = {
  before: Item;
  after: Item;
  same_snapshot: boolean;
  reasons: string[];
  delta: { numerator: number; denominator: number | null; value: string | null } | null;
  rule_changes: { field: string; before: unknown; after: unknown }[];
};
const fields: Record<string, string> = {
  kind: "指标类型",
  unit: "单位",
  direction: "评价方向",
  numerator: "分子或对象",
  denominator: "分母",
  ratio_scale: "比例形式",
  inclusion: "纳入条件",
  exclusion: "排除条件",
  dedupe_keys: "去重键",
  nulls: "空值处理",
  anomalies: "异常值处理",
  business_date: "业务日期",
  timezone: "时区",
  periods: "周期",
  dimensions: "维度",
  cutoff_rule: "截止规则",
  late_rule: "补报规则",
  source_note: "来源",
  mapping_note: "映射",
  precision: "小数位数",
  rounding: "舍入规则",
  zero_denominator: "零分母处理",
  threshold: "目标阈值",
  references: "标准引用",
};
const limitations: Record<string, string> = {
  different_period: "统计期间不同，无法计算直接差值。",
  different_mapping: "历史组织映射不同，无法计算直接差值。",
  different_basis: "统计定义或计量单位不同，无法计算直接差值。",
  protected: "至少一侧结果受授权或小样本规则保护，差值已隐藏。",
};
const options = ref<Item[]>([]);
const left = ref(props.baseId);
const right = ref<number>();
const result = ref<Comparison>();
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
let offset = 0;

function name(item: Item) {
  return `运行 #${item.id} · 口径第 ${item.version_number} 版`;
}

function printable(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.map(printable).join("、");
  if (typeof value === "object") return Object.values(value).map(printable).join(" · ");
  return String(value);
}

async function load(append = false) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    if (!append) {
      offset = 0;
      if (props.baseId) {
        const base = await api<Item>(props.path + "/" + props.baseId);
        options.value = [base];
      }
    }
    const page = await api<Page<Item>>(props.path, { params: { offset } });
    offset += page.items.length;
    const found = new Map(options.value.map((item) => [item.id, item]));
    for (const item of page.items) if (item.status === "succeeded") found.set(item.id, item);
    options.value = [...found.values()];
    more.value = page.has_more;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function compare() {
  if (!left.value || !right.value || left.value === right.value || loading.value) return;
  loading.value = true;
  failed.value = false;
  result.value = undefined;
  const params = { left_id: left.value, right_id: right.value };
  try {
    const data = await api<Comparison>(props.path + "/compare", { params });
    if (params.left_id === left.value && params.right_id === right.value) result.value = data;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(() => void load());
</script>
<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.55rem;
  align-items: center;
}
.actions :deep(.el-select) {
  width: min(100%, 18rem);
}
.actions :deep(.el-button) {
  margin: 0;
}
.readings {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr));
  gap: 0.55rem;
}
.readings section {
  padding: 0.8rem;
  border: 1px solid var(--el-border-color-light);
  border-radius: 0.35rem;
}
p {
  overflow-wrap: anywhere;
}
</style>
