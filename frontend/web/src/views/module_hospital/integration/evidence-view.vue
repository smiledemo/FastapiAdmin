<template>
  <dl>
    <template v-for="(item, key) in entries" :key="key">
      <dt>
        {{ labels?.[key] ?? names[key] ?? (Array.isArray(data) ? "#" + (Number(key) + 1) : key) }}
      </dt>
      <dd v-if="item !== null && typeof item === 'object'">
        <details v-if="Object.keys(item).length" @toggle="toggle($event, String(key))">
          <summary>{{ Object.keys(item).length }} 项</summary>
          <EvidenceView v-if="expanded.has(String(key))" :data="item" :labels="labels" />
        </details>
        <span v-else>无</span>
      </dd>
      <dd v-else>{{ item == null ? "—" : item === true ? "是" : item === false ? "否" : item }}</dd>
    </template>
  </dl>
</template>
<script setup lang="ts">
import { computed, reactive } from "vue";
const props = defineProps<{ data: unknown; labels?: Record<string, string> }>();
const entries = computed(
  () => Object.fromEntries(Object.entries(props.data ?? {})) as Record<string, unknown>
);
const expanded = reactive(new Set<string>());
function toggle(e: Event, k: string) {
  if ((e.target as HTMLDetailsElement).open) expanded.add(k);
  else expanded.delete(k);
}
const names: Record<string, string> = {
  id: "编号",
  table_key: "目标表",
  title: "名称",
  name: "技术名称",
  code: "编码",
  input: "输入",
  kind: "类别",
  status: "状态",
  created_at: "登记时间",
  created_by: "登记人",
  previous_id: "上一版本",
  version: "版本",
  source_id: "来源编号",
  source_revision: "来源修订",
  snapshot: "冻结快照",
  definition: "定义",
  source: "来源",
  rules: "规则",
  mappings: "字段映射",
  caliber: "指标口径",
  quality: "质控",
  dataset: "数据集",
  dataset_id: "数据集编号",
  dataset_version_id: "数据集版本",
  table: "表",
  tables: "表清单",
  fields: "字段",
  scope_code: "执行范围",
  sha256: "摘要",
  bindings: "字段绑定",
  target: "目标字段",
  sources: "源字段",
  operation: "转换方法",
  codes: "编码对照",
  change_note: "变更说明",
  change_kind: "变更类别",
  data_from: "适用开始日",
  data_until: "适用截止日",
  before: "基准",
  after: "对照",
  environment: "执行环境",
  pending_verification: "待核实",
  reports: "报告",
  metric_runs: "指标运行",
  metric_batches: "指标批次",
  collection_batches: "采集批次",
  assessment_rounds: "评审轮次",
  source_fields: "源字段",
  items: "记录",
  has_more: "有更多记录",
  indicator_references: "指标引用",
  changes: "变更",
  impact: "影响范围",
  properties: "属性",
};
</script>
<style scoped>
dl {
  display: grid;
  grid-template-columns: minmax(80px, 22%) minmax(0, 1fr);
  overflow-wrap: anywhere;
}
dt,
dd {
  padding: 6px;
  margin: 0;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
dt {
  color: var(--el-text-color-secondary);
}
summary {
  cursor: pointer;
  color: var(--el-color-primary);
}
</style>
