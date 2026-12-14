<template>
  <section v-loading="busy" class="warehouse">
    <div class="warehouse-actions">
      <h2>省标中间库</h2>
      <ElButton :disabled="busy" @click="refresh(0)">刷新批次</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <details v-if="page?.can_findings">
      <summary>护理与产科指标 · 合成样本试算</summary>
      <MetricExamples />
    </details>
    <details v-if="page?.can_write">
      <summary>转换入库</summary>
      <ElForm label-position="top" :disabled="busy" @submit.prevent="bind">
        <div class="warehouse-grid">
          <ElFormItem label="数据集及执行范围">
            <ElSelect v-model="scopeKey" @change="clearPin">
              <ElOption
                v-for="scope in scopes"
                :key="scope.key"
                :value="scope.key"
                :label="scope.label"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="业务日期">
            <ElDatePicker v-model="businessOn" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem label="采集批次编号">
            <ElInputNumber v-model="sourceBatch" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="已通过的源质控运行编号">
            <ElInputNumber v-model="sourceQuality" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="已有执行绑定编号（可选）">
            <ElInputNumber v-model="savedPinId" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
        </div>
        <div class="warehouse-actions">
          <ElButton native-type="submit" type="primary" :disabled="!canBind"
            >选择并绑定版本</ElButton
          >
          <ElButton v-if="error && canBind" @click="rebind">重新查询生效版本</ElButton>
          <ElButton :disabled="!scopeKey || !savedPinId || busy" @click="recover"
            >读取已有绑定</ElButton
          >
          <ElButton v-if="moreScopes" :disabled="busy" @click="loadScopes">更多范围</ElButton>
        </div>
      </ElForm>
      <ElForm v-if="pin" label-position="top" :disabled="busy" @submit.prevent="submit">
        <p role="status">
          已绑定 #{{ pin.id }} · 组合 #{{ pin.bundle_id }} · {{ pin.business_on }} ·
          {{ pin.input_ref }}
        </p>
        <ElFormItem label="固定组合中的目标映射">
          <ElSelect v-model="mappingId">
            <ElOption
              v-for="item in pin.manifest.mappings"
              :key="item.id"
              :value="item.id"
              :label="item.table_key + ' · ' + item.version + ' · 接口 #' + item.source_id"
            />
          </ElSelect>
        </ElFormItem>
        <ElButton type="primary" native-type="submit" :disabled="!canSubmit">开始入库</ElButton>
      </ElForm>
    </details>

    <ElEmpty v-if="page && !page.items.length" description="暂无中间库批次" />
    <ElTable v-if="page?.items.length" :data="page.items">
      <ElTableColumn prop="id" label="批次编号" width="95" />
      <ElTableColumn prop="table_key" label="目标表" min-width="140" />
      <ElTableColumn prop="business_on" label="业务日期" min-width="115" />
      <ElTableColumn prop="bundle_id" label="组合编号" width="95" />
      <ElTableColumn label="中间库状态" min-width="120">
        <template #default="{ row }">{{ statusLabels[row.status] }}</template>
      </ElTableColumn>
      <ElTableColumn prop="row_count" label="入库行数" width="95" />
      <ElTableColumn label="查看" width="100">
        <template #default="{ row }">
          <ElButton link type="primary" :disabled="busy" @click="open(row.id)">批次详情</ElButton>
        </template>
      </ElTableColumn>
    </ElTable>
    <div v-if="offset || page?.has_more" class="warehouse-actions">
      <ElButton :disabled="busy || !offset" @click="refresh(offset - 50)">上一页</ElButton>
      <ElButton :disabled="busy || !page?.has_more" @click="refresh(offset + 50)">下一页</ElButton>
    </div>

    <section v-if="detail">
      <h3>中间库批次 #{{ detail.id }}</h3>
      <p>
        {{ statusLabels[detail.status] }} · 来源 {{ detail.source_count }} 行 · 入库
        {{ detail.row_count }} 行
      </p>
      <p>
        执行绑定 #{{ detail.pin_id }} · 采集批次 #{{ detail.collection_batch_id }} · 源质控 #{{
          detail.source_quality_id
        }}
      </p>
      <details>
        <summary>固定版本与摘要</summary>
        <dl class="warehouse-trace">
          <dt>组合摘要</dt>
          <dd>{{ detail.bundle_sha256 }}</dd>
          <dt>映射摘要</dt>
          <dd>{{ detail.mapping_sha256 }}</dd>
          <dt>源快照摘要</dt>
          <dd>{{ detail.source_sha256 }}</dd>
          <dt>输出摘要</dt>
          <dd>{{ detail.output_sha256 || "无入库输出" }}</dd>
        </dl>
      </details>
      <p v-if="detail.evidence.conversion_rejected">
        转换拒绝 {{ detail.evidence.conversion_rejected }} 行。
      </p>
      <ul v-if="detail.evidence.target_quality.length">
        <li
          v-for="check in detail.evidence.target_quality"
          :key="check.quality_version_id + '-' + check.rule_id"
        >
          {{ check.rule_id }} · {{ check.field }} · {{ check.passed ? "通过" : "未通过" }} · 异常
          {{ check.unexpected_count }}
        </li>
      </ul>
      <ElButton
        v-if="page?.can_findings && detail.evidence.findings_total"
        :disabled="busy"
        @click="loadFindings(0)"
      >
        查看异常位置
      </ElButton>
      <template v-if="findings">
        <p>
          共 {{ findings.total }} 项异常<span v-if="findings.truncated">，明细保留前 200 项</span>。
        </p>
        <details v-if="findings.conversion_groups?.length" open>
          <summary>全部转换异常按字段和原因汇总</summary>
          <ElTable :data="findings.conversion_groups" max-height="300">
            <ElTableColumn label="字段">
              <template #default="{ row }">{{ row.field || "主键" }}</template>
            </ElTableColumn>
            <ElTableColumn label="原因">
              <template #default="{ row }">{{ findingLabels[row.code] || row.code }}</template>
            </ElTableColumn>
            <ElTableColumn prop="count" label="异常次数" sortable />
          </ElTable>
        </details>
        <ul>
          <li v-for="(item, index) in findings.items" :key="index">
            {{ item.row ? "第 " + item.row + " 行" : "批次" }} · {{ item.field || "主键" }} ·
            {{ findingLabels[item.code] || item.code }}
          </li>
        </ul>
        <div v-if="findingsOffset || findings.has_more" class="warehouse-actions">
          <ElButton :disabled="busy || !findingsOffset" @click="loadFindings(findingsOffset - 50)"
            >上一页</ElButton
          >
          <ElButton
            :disabled="busy || !findings.has_more"
            @click="loadFindings(findingsOffset + 50)"
            >下一页</ElButton
          >
        </div>
      </template>
      <StandardMetricCheck
        v-if="page?.can_findings && detail.status === 'ready'"
        :key="detail.id"
        :batch-id="detail.id"
        :candidates="
          page.items.filter(
            (row) =>
              row.id !== detail?.id &&
              row.status === 'ready' &&
              row.mapping_id === detail?.mapping_id &&
              row.bundle_id === detail?.bundle_id
          )
        "
      />
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import MetricExamples from "./metric-examples.vue";
import StandardMetricCheck from "./standard-metric-check.vue";

type Bundle = { dataset_id: number; scope_code: string };
type Mapping = { id: number; table_key: string; version: string; source_id: number };
type Pin = {
  id: number;
  bundle_id: number;
  business_on: string;
  input_ref: string;
  purpose: string;
  manifest: { mappings: Mapping[] };
};
type Warehouse = {
  id: number;
  pin_id: number;
  bundle_id: number;
  bundle_sha256: string;
  mapping_id: number;
  mapping_sha256: string;
  source_sha256: string;
  output_sha256: string | null;
  table_key: string;
  business_on: string;
  collection_batch_id: number;
  source_quality_id: number;
  row_count: number;
  source_count: number;
  status: "ready" | "rejected";
};
type Details = Warehouse & {
  evidence: {
    conversion_rejected: number;
    findings_total: number;
    target_quality: {
      quality_version_id: number;
      rule_id: string;
      field: string;
      unexpected_count: number;
      passed: boolean;
    }[];
  };
};
type Page<T> = { items: T[]; has_more: boolean };
type WarehousePage = Page<Warehouse> & { can_write: boolean; can_findings: boolean };
type Findings = Page<{ row: number | null; field: string | null; code: string }> & {
  total: number;
  truncated: boolean;
  conversion_groups?: { field: string | null; code: string; count: number }[] | null;
};

const standard = "/integration/standard-release-bundles";
const warehouse = "/integration/standard-warehouse";
const bundles = ref<Bundle[]>([]);
const moreScopes = ref(false);
const page = ref<WarehousePage>();
const offset = ref(0);
const detail = ref<Details>();
const findings = ref<Findings>();
const findingsOffset = ref(0);
const busy = ref(false);
const error = ref("");
const scopeKey = ref("");
const businessOn = ref("");
const sourceBatch = ref<number>();
const sourceQuality = ref<number>();
const savedPinId = ref<number>();
const pin = ref<Pin>();
const mappingId = ref<number>();
let pendingBind: { identity: string; effectiveId: number; key: string } | undefined;
let pendingLoad: { identity: string; key: string } | undefined;

const scopes = computed(() => [
  ...new Map(
    bundles.value.map((item) => {
      const key = item.dataset_id + "/" + item.scope_code;
      return [key, { key, label: "数据集 #" + item.dataset_id + " · " + item.scope_code, ...item }];
    })
  ).values(),
]);
const selectedScope = computed(() => scopes.value.find((item) => item.key === scopeKey.value));
const scopePath = computed(() => {
  const item = selectedScope.value;
  return item
    ? standard + "/effective/" + item.dataset_id + "/" + encodeURIComponent(item.scope_code)
    : "";
});
const canBind = computed(
  () =>
    !!(
      scopePath.value &&
      businessOn.value &&
      sourceBatch.value &&
      sourceQuality.value &&
      !busy.value
    )
);
const canSubmit = computed(
  () =>
    !!(
      pin.value &&
      sourceBatch.value &&
      sourceQuality.value &&
      mappingId.value &&
      !busy.value &&
      pin.value.input_ref === "collection-batch." + sourceBatch.value
    )
);
const statusLabels: Record<string, string> = { ready: "已入库", rejected: "质控或转换拒绝" };
const findingLabels: Record<string, string> = {
  target_rule_failed: "目标规则未通过",
  empty_target: "批次为空",
  duplicate_primary_key: "主键冲突",
  required: "缺少必填项",
  type: "数据类型错误",
  length: "长度超限",
  precision: "精度超限",
  unmapped_code: "源编码缺少映射",
  unknown_code: "目标编码未登记",
  conditional_required: "满足条件但漏填",
  condition_input_missing: "缺少必填条件所需字段",
  retired_code: "目标编码已停用",
  code_outside_period: "编码超出适用期",
};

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

async function readPage(pageOffset: number) {
  page.value = await api<WarehousePage>(warehouse + "/batches", { params: { offset: pageOffset } });
  offset.value = pageOffset;
}

function refresh(pageOffset: number) {
  return perform("批次查询失败，请核对权限后重试。", () => readPage(pageOffset));
}

async function fetchScopes() {
  const next = await api<Page<Bundle>>(standard, { params: { offset: bundles.value.length } });
  bundles.value.push(...next.items);
  moreScopes.value = next.has_more;
}

function loadScopes() {
  return perform("执行范围加载失败。", fetchScopes);
}

function clearPin() {
  pin.value = undefined;
  mappingId.value = undefined;
  savedPinId.value = undefined;
  pendingBind = undefined;
}

function selectPin(value: Pin) {
  pin.value = value;
  savedPinId.value = value.id;
  mappingId.value =
    value.manifest.mappings.length === 1 ? value.manifest.mappings[0]?.id : undefined;
}

function bind() {
  const scope = selectedScope.value;
  if (!scope || !canBind.value) return;
  const input = {
    dataset_id: scope.dataset_id,
    scope_code: scope.scope_code,
    business_on: businessOn.value,
    collection_batch_id: sourceBatch.value,
    quality_id: sourceQuality.value,
  };
  const identity = JSON.stringify(input);
  return perform("绑定未完成，请核对业务日期、采集批次及质控运行后重试。", async () => {
    if (pendingBind?.identity !== identity) {
      const resolution = await api<{ status: string; event?: { id: number } }>(
        scopePath.value + "/resolve",
        { params: { on: input.business_on } }
      );
      if (resolution.status !== "selected" || !resolution.event) {
        error.value = "该业务日期没有可绑定的生效版本。";
        return;
      }
      pendingBind = { identity, effectiveId: resolution.event.id, key: newKey() };
    }
    const binding = await api<Pin>(warehouse + "/bindings", {
      method: "post",
      data: { ...input, effective_id: pendingBind.effectiveId },
      headers: { "Idempotency-Key": pendingBind.key },
    });
    selectPin(binding);
    pendingBind = undefined;
  });
}

function rebind() {
  pendingBind = undefined;
  return bind();
}

function recover() {
  return perform("绑定查询失败，请核对执行范围、编号和创建人。", async () => {
    const binding = await api<Pin>(scopePath.value + "/pins/" + savedPinId.value);
    const batch = /^collection-batch[.](\d+)$/.exec(binding.input_ref);
    if (binding.purpose !== "conversion" || !batch) {
      error.value = "该绑定没有对应的中间库采集输入。";
      return;
    }
    selectPin(binding);
    sourceBatch.value = Number(batch[1]);
  });
}

function submit() {
  if (!canSubmit.value || !pin.value) return;
  const input = {
    collection_batch_id: sourceBatch.value,
    quality_id: sourceQuality.value,
    pin_id: pin.value.id,
    mapping_id: mappingId.value,
  };
  const identity = JSON.stringify(input);
  if (pendingLoad?.identity !== identity) pendingLoad = { identity, key: newKey() };
  const key = pendingLoad.key;
  return perform("入库未完成，请核对固定映射和源快照后用原请求重试。", async () => {
    detail.value = await api<Details>(warehouse + "/batches", {
      method: "post",
      data: input,
      headers: { "Idempotency-Key": key },
      timeout: 100_000,
    });
    findings.value = undefined;
    try {
      await readPage(0);
    } catch {
      error.value = "入库结果已保存，批次列表刷新失败。";
    }
  });
}

function open(id: number) {
  return perform("批次详情加载失败。", async () => {
    findings.value = undefined;
    detail.value = await api<Details>(warehouse + "/batches/" + id);
  });
}

function loadFindings(pageOffset: number) {
  return perform("异常位置查询失败，请核对明细授权。", async () => {
    findings.value = await api<Findings>(warehouse + "/batches/" + detail.value?.id + "/findings", {
      params: { offset: pageOffset },
    });
    findingsOffset.value = pageOffset;
  });
}

onMounted(() =>
  perform("中间库加载失败。", async () => {
    await readPage(0);
    if (page.value?.can_write) await fetchScopes();
  })
);
</script>

<style scoped>
.warehouse {
  display: grid;
  gap: 16px;
}

.warehouse-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 230px), 1fr));
  gap: 0 16px;
}

.warehouse-grid :deep(.el-input-number),
.warehouse-grid :deep(.el-date-editor) {
  width: 100%;
}

.warehouse-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.warehouse-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.warehouse details > form {
  margin-top: 12px;
}

.warehouse-trace dd {
  margin-inline-start: 0;
  overflow-wrap: anywhere;
}
</style>
