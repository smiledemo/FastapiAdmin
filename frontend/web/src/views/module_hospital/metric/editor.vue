<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <div v-if="options" class="fields">
      <ElFormItem label="指标编码" required>
        <ElInput
          v-model.trim="identity.code"
          maxlength="64"
          placeholder="例如 QUALITY-READMISSION"
        />
      </ElFormItem>
      <ElFormItem label="指标名称" required
        ><ElInput v-model.trim="identity.name" maxlength="150"
      /></ElFormItem>
      <ElFormItem label="归口科室" required>
        <ElSelect v-model="identity.department_id" filterable>
          <ElOption
            v-for="row in options.departments"
            :key="row.id"
            :value="row.id"
            :label="row.name"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="归口院区">
        <ElSelect v-model="identity.campus_id" filterable clearable placeholder="不限归口院区">
          <ElOption
            v-for="row in options.campuses"
            :key="row.id"
            :value="row.id"
            :label="row.name"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="口径负责人" required>
        <ElSelect
          v-model="identity.responsible_id"
          filterable
          remote
          :remote-method="loadPeople"
          :loading="loadingPeople"
          placeholder="搜索姓名或账号"
        >
          <ElOption
            v-for="row in people"
            :key="row.id"
            :value="row.id"
            :label="`${row.name || row.username}（${row.username}）`"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="密级">
        <ElSelect v-model="identity.classification">
          <ElOption :value="0" label="普通" /><ElOption :value="1" label="内部" /><ElOption
            :value="2"
            label="敏感"
          />
        </ElSelect>
      </ElFormItem>
    </div>
    <h4>定义与计算口径</h4>
    <div class="fields">
      <ElFormItem label="指标类型">
        <ElSelect v-model="formula.kind" @change="changeKind">
          <ElOption v-for="(label, key) in kinds" :key="key" :value="key" :label="label" />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="单位" required
        ><ElInput v-model.trim="formula.unit" maxlength="24" placeholder="例如 人次、%"
      /></ElFormItem>
      <ElFormItem label="评价方向">
        <ElSelect v-model="formula.direction">
          <ElOption v-for="(label, key) in directions" :key="key" :value="key" :label="label" />
        </ElSelect>
      </ElFormItem>
      <ElFormItem label="目标阈值"
        ><ElInput v-model.trim="threshold" maxlength="20" placeholder="选填，按所选单位"
      /></ElFormItem>
    </div>
    <ElFormItem :label="formula.kind === 'ratio' ? '分子定义' : '计数对象'" required>
      <ElInput v-model.trim="formula.numerator" type="textarea" maxlength="600" />
    </ElFormItem>
    <ElFormItem v-if="formula.kind === 'ratio'" label="分母定义" required>
      <ElInput v-model.trim="formula.denominator!" type="textarea" maxlength="600" />
    </ElFormItem>
    <div class="fields">
      <ElFormItem label="纳入条件" required
        ><ElInput v-model.trim="formula.inclusion" type="textarea" maxlength="600"
      /></ElFormItem>
      <ElFormItem label="排除条件" required
        ><ElInput v-model.trim="formula.exclusion" type="textarea" maxlength="600"
      /></ElFormItem>
      <ElFormItem label="去重键"
        ><ElInput v-model.trim="dedupeKeys" placeholder="多个字段用逗号隔开" maxlength="810"
      /></ElFormItem>
      <ElFormItem label="空值处理">
        <ElSelect v-model="formula.nulls"
          ><ElOption v-for="(label, key) in nullRules" :key="key" :value="key" :label="label"
        /></ElSelect>
      </ElFormItem>
    </div>
    <ElFormItem label="异常值处理" required
      ><ElInput v-model.trim="formula.anomalies" type="textarea" maxlength="600"
    /></ElFormItem>
    <div v-if="formula.kind === 'ratio'" class="fields">
      <ElFormItem label="比例形式">
        <ElSelect v-model="formula.ratio_scale" @change="updateUnit"
          ><ElOption v-for="(label, key) in scales" :key="key" :value="key" :label="label"
        /></ElSelect>
      </ElFormItem>
      <ElFormItem label="小数位数"
        ><ElInputNumber v-model="formula.precision" :min="0" :max="6" :precision="0"
      /></ElFormItem>
      <ElFormItem label="舍入规则">
        <ElSelect v-model="formula.rounding"
          ><ElOption v-for="(label, key) in rounding" :key="key" :value="key" :label="label"
        /></ElSelect>
      </ElFormItem>
      <ElFormItem label="零分母处理">
        <ElSelect v-model="formula.zero_denominator"
          ><ElOption v-for="(label, key) in zeroRules" :key="key" :value="key" :label="label"
        /></ElSelect>
      </ElFormItem>
    </div>
    <h4>时间、维度和来源</h4>
    <div class="fields">
      <ElFormItem label="业务日期字段" required
        ><ElInput
          v-model.trim="formula.business_date"
          maxlength="80"
          placeholder="例如 discharge_date"
      /></ElFormItem>
      <ElFormItem label="时区" required
        ><ElInput v-model.trim="formula.timezone" maxlength="64"
      /></ElFormItem>
      <ElFormItem label="统计周期" required>
        <ElCheckboxGroup v-model="formula.periods">
          <ElCheckbox v-for="(label, key) in periods" :key="key" :value="key">{{
            label
          }}</ElCheckbox>
        </ElCheckboxGroup>
      </ElFormItem>
      <ElFormItem label="组织维度">
        <ElCheckboxGroup v-model="formula.dimensions">
          <ElCheckbox v-for="(label, key) in dimensions" :key="key" :value="key">{{
            label
          }}</ElCheckbox>
        </ElCheckboxGroup>
      </ElFormItem>
      <ElFormItem label="数据截止规则" required
        ><ElInput v-model.trim="formula.cutoff_rule" type="textarea" maxlength="600"
      /></ElFormItem>
      <ElFormItem label="迟到与补报规则" required
        ><ElInput v-model.trim="formula.late_rule" type="textarea" maxlength="600"
      /></ElFormItem>
      <ElFormItem label="数据来源及字段" required
        ><ElInput v-model.trim="formula.source_note" type="textarea" maxlength="600"
      /></ElFormItem>
      <ElFormItem label="归属或代码映射"
        ><ElInput v-model.trim="formula.mapping_note" type="textarea" maxlength="600"
      /></ElFormItem>
    </div>
    <h4>体系与标准引用</h4>
    <section v-for="(row, index) in formula.references" :key="index" class="reference">
      <div class="fields">
        <ElFormItem label="所属体系">
          <ElSelect v-model="row.system"
            ><ElOption v-for="(label, key) in systems" :key="key" :value="key" :label="label"
          /></ElSelect>
        </ElFormItem>
        <ElFormItem label="体系版本" required
          ><ElInput v-model.trim="row.edition" maxlength="80"
        /></ElFormItem>
        <ElFormItem label="标准条款或指标编码" required
          ><ElInput v-model.trim="row.code" maxlength="100"
        /></ElFormItem>
        <ElFormItem label="对应说明"
          ><ElInput v-model.trim="row.note" maxlength="250"
        /></ElFormItem>
      </div>
      <ElButton
        link
        type="danger"
        :disabled="formula.references.length <= 1"
        @click="formula.references.splice(index, 1)"
        >移除引用</ElButton
      >
    </section>
    <ElButton
      :disabled="formula.references.length >= 12"
      @click="formula.references.push({ system: 'operations', edition: '', code: '', note: '' })"
      >添加体系引用</ElButton
    >
    <ElFormItem class="reason" label="编制或调整说明" required
      ><ElInput v-model.trim="reason" type="textarea" maxlength="600"
    /></ElFormItem>
    <ElCheckbox v-model="important" :disabled="!!version?.important"
      >重要变更，需两人独立复核</ElCheckbox
    >
    <p v-if="validation" class="error" role="alert">{{ validation }}</p>
    <footer>
      <ElButton type="primary" native-type="submit" :loading="saving">保存口径草稿</ElButton>
    </footer>
  </ElForm>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import {
  blankFormula,
  directions,
  dimensions,
  kinds,
  nullRules,
  periods,
  rounding,
  scales,
  systems,
  zeroRules,
  type Named,
  type Options,
  type VersionDetail,
} from "./types";

const props = defineProps<{
  options?: Options;
  definitionId?: number;
  initial?: VersionDetail;
  version?: VersionDetail;
}>();
const emit = defineEmits<{ saved: [number] }>();
const source = props.version || props.initial;
const formula = ref(
  source
    ? (JSON.parse(JSON.stringify(source.formula)) as ReturnType<typeof blankFormula>)
    : blankFormula()
);
const threshold = ref(formula.value.threshold || "");
const dedupeKeys = ref(formula.value.dedupe_keys.join(", "));
const reason = ref(props.version?.reason || "");
const important = ref(!!props.version?.important);
const identity = ref<{
  code: string;
  name: string;
  department_id?: number;
  campus_id?: number;
  responsible_id?: number;
  classification: number;
}>({
  code: "",
  name: "",
  classification: 1,
});
const people = ref<(Named & { username: string })[]>([]);
const loadingPeople = ref(false);
const saving = ref(false);
const validation = ref("");
let sequence = 0;
let fingerprint = "";
let key = newKey();

async function loadPeople(keyword = "") {
  const current = ++sequence;
  loadingPeople.value = true;
  try {
    const result = await api<(Named & { username: string })[]>("/metrics/people", {
      params: { keyword },
    });
    if (current === sequence) people.value = result;
  } catch {
    if (current === sequence) people.value = [];
  } finally {
    if (current === sequence) loadingPeople.value = false;
  }
}

function updateUnit(scale: keyof typeof scales) {
  formula.value.unit = { percent: "%", per_mille: "‰", per_ten_thousand: "‱", fraction: "比值" }[
    scale
  ];
}

function changeKind() {
  const body = formula.value;
  if (body.kind === "count") {
    body.denominator = body.ratio_scale = body.zero_denominator = null;
    body.precision = 0;
  } else {
    body.denominator = "";
    body.ratio_scale = "percent";
    updateUnit("percent");
    body.zero_denominator = "null";
    body.precision = 2;
  }
}

function payload() {
  const body = formula.value;
  if (
    props.options &&
    (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(identity.value.code) ||
      !identity.value.name ||
      !identity.value.department_id ||
      !identity.value.responsible_id)
  ) {
    validation.value = "请填写有效编码、指标名称、归口科室和负责人。";
    return;
  }
  if (
    ![
      body.unit,
      body.numerator,
      body.inclusion,
      body.exclusion,
      body.anomalies,
      body.cutoff_rule,
      body.late_rule,
      body.source_note,
      body.timezone,
      reason.value,
    ].every(Boolean) ||
    (body.kind === "ratio" && !body.denominator)
  ) {
    validation.value = "请补齐带星号的口径项目及调整说明。";
    return;
  }
  const keys = dedupeKeys.value
    .split(/[,，]/)
    .map((value) => value.trim())
    .filter(Boolean);
  if (
    !body.periods.length ||
    !/^[^\s,，;；]{1,80}$/.test(body.business_date) ||
    keys.length > 10 ||
    keys.some((value) => !/^[^\s,，;；]{1,80}$/.test(value)) ||
    new Set(keys).size !== keys.length
  ) {
    validation.value =
      "请选择统计周期，业务日期和去重键须为有效字段名，去重键最多十项且须互不重复。";
    return;
  }
  const references = body.references.map((row) =>
    JSON.stringify([row.system, row.edition.toLowerCase(), row.code.toLowerCase()])
  );
  if (
    body.references.some((row) => !row.edition || !row.code) ||
    new Set(references).size !== references.length
  ) {
    validation.value = "请填写明确且不重复的体系版本与条款或指标编码。";
    return;
  }
  if (threshold.value && !/^-?\d{1,12}(\.\d{1,6})?$/.test(threshold.value)) {
    validation.value = "目标阈值最多 12 位整数及 6 位小数。";
    return;
  }
  return {
    formula: { ...body, dedupe_keys: keys, threshold: threshold.value || null },
    reason: reason.value,
    important: important.value,
  };
}

async function save() {
  if (saving.value) return;
  validation.value = "";
  const values = payload();
  if (!values) return;
  const data = props.options
    ? { ...values, ...identity.value }
    : props.version
      ? { ...values, revision: props.version.revision }
      : values;
  const body = JSON.stringify(data);
  if (fingerprint !== body) key = newKey();
  fingerprint = body;
  let path = props.definitionId ? `/metrics/${props.definitionId}/versions` : "/metrics";
  if (props.version) path += "/" + props.version.id;
  saving.value = true;
  try {
    const result = await api<{ id: number }>(path, {
      method: props.version ? "put" : "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    emit("saved", result.id);
  } catch {
    // The request client displays the server error and the same form can be retried.
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  if (props.options) void loadPeople();
});
</script>

<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr));
  gap: 0 1rem;
}
footer,
.reason {
  margin-top: 1rem;
}
.reference {
  padding: 0.8rem;
  margin-bottom: 0.6rem;
  border: 1px solid var(--el-border-color-light);
  border-radius: 0.4rem;
}
.error {
  color: var(--el-color-danger);
}
</style>
