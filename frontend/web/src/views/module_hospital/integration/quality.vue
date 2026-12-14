<template>
  <section v-loading="busy" class="quality">
    <h2>数据质控</h2>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <div class="bar">
      <ElSelect
        placeholder="选择水位流"
        :model-value="stream"
        @change="choose"
        style="width: 300px"
      >
        <ElOption
          v-for="s in streams"
          :key="s.id"
          :value="s.id"
          :label="'#' + s.id + ' · ' + s.template + ' ' + s.template_version"
        />
      </ElSelect>
      <LedgerPages
        :offset="so"
        :more="sm"
        :busy="busy"
        @page="(p) => perform(() => loadStreams(base + '/streams', p))"
      />
      <ElButton @click="refresh">刷新</ElButton>
    </div>
    <template v-if="stream">
      <h3>水位流 #{{ stream }} · 规则版本</h3>
      <details v-if="manage">
        <summary>编制新版本</summary>
        <ElForm label-position="top" :disabled="busy" @submit.prevent="create">
          <ElFormItem label="版本号"
            ><ElInput v-model.trim="version" placeholder="如 QC-2026-01"
          /></ElFormItem>
          <ElCheckbox v-model="empty">允许空批次</ElCheckbox>
          <article v-for="(rule, i) in rules" :key="i">
            <div class="grid">
              <ElFormItem label="规则编号"><ElInput v-model.trim="rule.id" /></ElFormItem>
              <ElFormItem label="字段名"
                ><ElInput v-model.trim="rule.field" :list="'quality-fields'"
              /></ElFormItem>
              <ElFormItem label="检查"
                ><ElSelect v-model="rule.kind"
                  ><ElOption
                    v-for="(name, k) in kinds"
                    :key="k"
                    :label="name"
                    :value="k" /></ElSelect
              ></ElFormItem>
              <ElFormItem label="允许异常行数"
                ><ElInputNumber v-model="rule.max_unexpected" :precision="0" :min="0" :max="100000"
              /></ElFormItem>
              <ElFormItem v-if="rule.kind === 'in_set'" label="允许值"
                ><ValueList v-model="rule.values" integer
              /></ElFormItem>
              <template v-if="rule.kind === 'between'">
                <ElFormItem label="最小值"><ElInputNumber v-model="rule.minimum" /></ElFormItem>
                <ElFormItem label="最大值"><ElInputNumber v-model="rule.maximum" /></ElFormItem>
              </template>
            </div>
            <ElButton link type="danger" :disabled="rules.length === 1" @click="rules.splice(i, 1)"
              >移除规则</ElButton
            >
          </article>
          <datalist id="quality-fields">
            <option v-for="f in streams.find((s) => s.id === stream)?.fields" :key="f" :value="f" />
          </datalist>
          <ElButton :disabled="rules.length >= 32" @click="rules.push(blank())">添加规则</ElButton>
          <ElButton native-type="submit" type="primary">登记草稿</ElButton>
        </ElForm>
      </details>
      <p v-if="!profiles.length">暂无已登记版本。未发布平台规则时可使用部署配置中的版本。</p>
      <article v-for="r in profiles" :key="r.id">
        <div class="bar">
          <strong>{{ r.version }} · {{ labels[r.status] }}</strong>
          <ElButton v-if="r.status === 'active' && run" @click="activeVersion = r.version"
            >选作执行版本</ElButton
          >
          <ElPopconfirm
            v-if="manage && r.status === 'draft'"
            title="发布后将替换该水位流的现行规则，确认发布？"
            @confirm="publish(r)"
            ><template #reference
              ><ElButton type="primary">发布版本</ElButton></template
            ></ElPopconfirm
          >
        </div>
        <p>允许空批次：{{ r.profile.allow_empty ? "是" : "否" }} · 摘要 {{ r.profile_hash }}</p>
        <ul>
          <li v-for="item in r.profile.rules" :key="item.id">
            {{ item.id }} · {{ item.field }} · {{ kinds[item.kind] }}
            <span v-if="item.kind === 'in_set'">{{ item.values?.join("、") }}</span>
            <span v-if="item.kind === 'between'"
              >{{ item.minimum ?? "不限" }} 至 {{ item.maximum ?? "不限" }}</span
            >
            · 允许 {{ item.max_unexpected }} 行异常
          </li>
        </ul>
      </article>
      <LedgerPages
        :offset="po"
        :more="pm"
        :busy="busy"
        @page="(p) => perform(() => loadProfiles(rulePath(), p))"
      />
      <template v-if="run">
        <h3>已提交批次</h3>
        <div class="bar">
          <ElSelect
            :model-value="batch"
            placeholder="选择批次"
            @change="selectBatch"
            style="width: 340px"
          >
            <ElOption
              v-for="b in batches"
              :key="b.id"
              :value="b.id"
              :label="'#' + b.id + ' · ' + b.source_count + ' 行 · ' + b.finalized_at"
            />
          </ElSelect>
          <LedgerPages
            :offset="bo"
            :more="bm"
            :busy="busy"
            @page="(p) => perform(() => loadBatches(batchPath(), p))"
          />
        </div>
        <template v-if="batch">
          <h3>批次 #{{ batch }} · 质控运行</h3>
          <div class="bar">
            <ElInput
              v-model.trim="activeVersion"
              placeholder="现行规则版本"
              style="width: 230px"
              :disabled="busy"
            /><ElButton type="primary" :disabled="!activeVersion" @click="execute"
              >运行质控</ElButton
            >
          </div>
          <p v-if="!runs.length">暂无质控运行</p>
          <article v-for="r in runs" :key="r.id">
            <strong
              >质控 #{{ r.id }} · {{ r.rules_version }} · {{ labels[r.status] ?? r.status }}</strong
            >
            <p>{{ r.created_at }} · 快照 {{ r.snapshot_hash || "—" }} · {{ r.diagnostic }}</p>
            <ElButton v-if="r.status === 'passed'" @click="release(r)">核验当前放行资格</ElButton>
            <p v-for="item in r.results" :key="item.id">
              {{ item.id }} · 异常 {{ item.unexpected_count }} / {{ item.element_count }} 行 · 允许
              {{ item.max_unexpected }} · {{ item.passed ? "通过" : "未通过" }}
              <ElButton
                v-if="findings && item.unexpected_count && r.findings_available"
                link
                type="primary"
                @click="show(r.id, item.id)"
                >查看异常位置</ElButton
              >
            </p>
          </article>
          <LedgerPages
            :offset="ro"
            :more="rm"
            :busy="busy"
            @page="(p) => perform(() => queryRuns(p))"
          />
          <template v-if="findings && focus">
            <h4>质控 #{{ focus.id }} · {{ focus.rule }} 异常位置</h4>
            <ElTable :data="positions"
              ><ElTableColumn prop="changed_at" label="变更时间" /><ElTableColumn
                prop="event_id"
                label="事件号" /><ElTableColumn prop="finding_ref" label="异常引用"
            /></ElTable>
            <LedgerPages
              :offset="fo"
              :more="fm"
              :busy="busy"
              @page="(p) => focus && show(focus.id, focus.rule, p)"
            />
          </template>
        </template>
      </template>
    </template>
  </section>
</template>
<script setup lang="ts">
import ValueList from "./value-list.vue";
import { ref, watch } from "vue";
import { api } from "../archive/intake";
import { ledger, operations, FormIssue } from "./ledger";
import LedgerPages from "./ledger-pages.vue";
const props = defineProps<{
  target?: { stream: number; batch: number };
  manage: boolean;
  run: boolean;
  findings: boolean;
}>();
const base = "/integration/quality";
const kinds = { not_null: "非空", unique: "唯一", in_set: "值集", between: "数值区间" };
const labels: Record<string, string> = {
  draft: "草稿",
  retired: "历史",
  active: "现行",
  passed: "通过",
  rejected: "未通过",
  error: "执行异常",
};
type Rule = {
  id: string;
  field: string;
  kind: keyof typeof kinds;
  max_unexpected: number;
  minimum?: number;
  maximum?: number;
  values: (string | number | boolean | null)[];
};
const blank = (): Rule => ({
  id: "",
  field: "",
  kind: "not_null",
  max_unexpected: 0,
  values: [""],
});
type Profile = {
  id: number;
  version: string;
  status: string;
  profile_hash: string;
  profile: { allow_empty: boolean; rules: (Omit<Rule, "values"> & { values?: unknown[] })[] };
};
type Result = {
  id: number;
  created_at: string;
  rules_version: string;
  snapshot_hash?: string;
  diagnostic?: string;
  status: string;
  findings_available: boolean;
  results: {
    id: string;
    unexpected_count: number;
    element_count: number;
    max_unexpected: number;
    passed: boolean;
  }[];
};
const { busy, error, message, perform, submit } = operations();
const stream = ref<number>(),
  batch = ref<number>(),
  version = ref(""),
  activeVersion = ref(""),
  empty = ref(false),
  rules = ref([blank()]);
const focus = ref<{ id: number; rule: string }>();
const {
  items: streams,
  load: loadStreams,
  offset: so,
  more: sm,
} = ledger<{ id: number; template: string; template_version: string; fields: string[] }>();
const { items: profiles, load: loadProfiles, offset: po, more: pm } = ledger<Profile>();
const {
  items: batches,
  load: loadBatches,
  offset: bo,
  more: bm,
} = ledger<{ id: number; source_count: number; finalized_at: string }>();
const { items: runs, load: loadRuns, offset: ro, more: rm } = ledger<Result>();
const {
  items: positions,
  load: loadPositions,
  offset: fo,
  more: fm,
} = ledger<{ event_id: number; changed_at: string; finding_ref: string }>();
const rulePath = () => base + "/streams/" + stream.value + "/rules";
const batchPath = () => base + "/streams/" + stream.value + "/batches";
const runPath = () => base + "/batches/" + batch.value + "/runs";
async function queryRuns(start = 0) {
  focus.value = undefined;
  positions.value = [];
  await loadRuns(runPath(), start);
}
async function loadCurrent() {
  await loadProfiles(rulePath());
  activeVersion.value = profiles.value.find((r) => r.status === "active")?.version ?? "";
  if (props.run) {
    await loadBatches(batchPath());
    if (batch.value) await queryRuns();
  }
}
function reset() {
  rules.value = [blank()];
  version.value = "";
  empty.value = false;
}
function choose(id: number, target?: number) {
  return perform(async () => {
    reset();
    stream.value = id;
    batch.value = target;
    focus.value = undefined;
    profiles.value = [];
    batches.value = [];
    runs.value = [];
    activeVersion.value = "";
    po.value = bo.value = ro.value = 0;
    pm.value = bm.value = rm.value = false;
    await loadCurrent();
  });
}
function refresh() {
  return perform(async () => {
    await loadStreams(base + "/streams");
    if (stream.value) await loadCurrent();
  });
}
function selectBatch(id: number) {
  return perform(async () => {
    batch.value = id;
    runs.value = [];
    ro.value = 0;
    rm.value = false;
    await queryRuns();
  });
}
function payload(r: Rule) {
  if (!r.id || !r.field || r.max_unexpected == null)
    throw new FormIssue("请填写规则编号、字段和允许异常行数。");
  const common = { id: r.id, field: r.field, kind: r.kind, max_unexpected: r.max_unexpected };
  if (r.kind === "in_set") {
    const values = r.values;
    if (!values.length || values.some((v) => v == null || v === ""))
      throw new FormIssue("请填写非空值集。");
    return { ...common, values };
  }
  if (r.kind === "between") {
    if (r.minimum == null && r.maximum == null) throw new FormIssue("请至少填写一个区间边界。");
    return { ...common, minimum: r.minimum, maximum: r.maximum };
  }
  return common;
}
function create() {
  return perform(async () => {
    if (!version.value) throw new FormIssue("请填写新版本号。");
    await api(rulePath(), {
      method: "post",
      data: { version: version.value, allow_empty: empty.value, rules: rules.value.map(payload) },
    });
    message.value = "已登记草稿 " + version.value;
    reset();
    await loadProfiles(rulePath());
  });
}
function publish(r: Profile) {
  return perform(async () => {
    await api(rulePath() + "/" + r.id + "/publish", {
      method: "post",
      data: { profile_hash: r.profile_hash },
    });
    message.value = "已发布 " + r.version;
    await loadCurrent();
  });
}
function execute() {
  return perform(async () => {
    const result = await submit<Result>(runPath(), { rules_version: activeVersion.value });
    message.value = "质控 #" + result.id + " · " + labels[result.status];
    await queryRuns();
  });
}
function release(r: Result) {
  return perform(async () => {
    const data = await api<{ eligible: boolean }>(runPath() + "/" + r.id + "/release", {
      timeout: 90000,
    });
    message.value = "质控 #" + r.id + (data.eligible ? " 当前可放行" : " 当前不可放行");
  });
}
function show(id: number, rule: string, start = 0) {
  return perform(async () => {
    focus.value = undefined;
    await loadPositions(runPath() + "/" + id + "/findings", start, { rule_id: rule });
    focus.value = { id, rule };
  });
}
watch(
  () => props.target,
  async (target) => {
    if (target) await choose(target.stream, target.batch);
    if (!streams.value.length) await perform(() => loadStreams(base + "/streams"));
  },
  { immediate: true }
);
</script>
<style scoped>
.quality {
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr));
  gap: 0 12px;
}
article,
details {
  border-top: 1px solid var(--el-border-color);
  padding: 14px 0;
}
summary {
  cursor: pointer;
}
[role="alert"] {
  color: var(--el-color-danger);
}
</style>
