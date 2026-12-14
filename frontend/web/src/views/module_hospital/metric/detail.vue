<template>
  <section class="detail" v-loading="loading">
    <p v-if="failed" role="alert">指标加载失败。<ElButton link @click="load()">重试</ElButton></p>
    <template v-if="detail">
      <h3>{{ detail.name }}</h3>
      <p>
        {{ detail.code }} · {{ detail.department }} · {{ detail.responsible
        }}<span v-if="detail.campus"> · {{ detail.campus }}</span>
      </p>
      <p v-if="detail.active">
        当前为第 {{ detail.active.number }} 版，{{ dateTime(detail.active.published_at) }} 生效
      </p>
      <p v-else>尚无生效口径。</p>
      <div class="actions">
        <ElButton v-if="detail.can_work_batches" @click="batchesOpen = true">填报批次</ElButton>
        <ElButton v-if="detail.can_run" @click="runsOpen = true">计算运行</ElButton>
        <ElButton v-if="detail.active" @click="analysisOpen = true">维度分析</ElButton>
        <ElButton
          v-if="detail.can_define && !detail.working"
          type="primary"
          @click="openEditor(false)"
          >新建口径版本</ElButton
        >
        <ElSelect
          v-model="selected"
          aria-label="选择口径版本"
          placeholder="选择口径版本"
          @change="(id) => loadVersion(id)"
        >
          <ElOption
            v-for="row in versions"
            :key="row.id"
            :value="row.id"
            :label="`第 ${row.number} 版 · ${row.active ? '当前生效' : statusLabels[row.status]}`"
          />
        </ElSelect>
        <ElButton v-if="detail.has_more" link @click="loadHistory">更多历史版本</ElButton>
      </div>
      <p v-if="versionFailed" role="alert">
        口径加载失败。<ElButton link @click="loadVersion(selected)">重试</ElButton>
      </p>
      <section v-if="version" v-loading="versionLoading">
        <h4>第 {{ version.number }} 版 · {{ statusLabels[version.status] }}</h4>
        <p v-if="version.important">本版需两人独立复核。</p>
        <p v-if="version.rollback_from">
          来源为已发布的历史口径
          <ElButton link @click="loadVersion(version.rollback_from!)">查看来源版本</ElButton>
        </p>
        <p>{{ version.reason }}</p>
        <div class="actions">
          <ElButton
            v-if="version.actions.includes('edit')"
            :disabled="busy"
            @click="openEditor(true)"
            >编辑草稿</ElButton
          >
          <ElButton
            v-for="action in workflowActions"
            :key="action"
            :disabled="busy"
            :type="
              action === 'publish' || action === 'submit' || action === 'approve'
                ? 'primary'
                : 'default'
            "
            @click="act(action)"
          >
            {{ actionLabels[action] }}
          </ElButton>
          <ElButton
            v-if="
              detail.can_define &&
              !detail.working &&
              version.status === 'published' &&
              !version.active
            "
            :disabled="busy"
            @click="rollback"
            >发起回滚</ElButton
          >
        </div>
        <dl class="formula">
          <div v-for="item in readings" :key="item.label">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value }}</dd>
          </div>
        </dl>
        <h4>体系与标准引用</h4>
        <ul>
          <li
            v-for="ref in version.formula.references"
            :key="[ref.system, ref.edition, ref.code].join('|')"
          >
            {{ systems[ref.system] }} · {{ ref.edition }} · {{ ref.code
            }}<span v-if="ref.note"> · {{ ref.note }}</span>
          </li>
        </ul>
        <template v-if="version.events">
          <h4>口径办理记录</h4>
          <ol class="events">
            <li v-for="row in version.events" :key="row.revision">
              <strong
                >{{ actionLabels[row.action] }} · {{ row.actor }} ·
                {{ dateTime(row.occurred_at) }}</strong
              >
              <p>{{ row.reason }}</p>
            </li>
          </ol>
          <ElButton
            v-if="version.has_more"
            :disabled="versionLoading"
            link
            @click="loadVersion(selected, version.events?.length)"
            >更早的办理记录</ElButton
          >
        </template>
      </section>
    </template>
    <ElDialog
      v-model="analysisOpen"
      title="维度分析"
      width="min(94vw, 820px)"
      append-to-body
      destroy-on-close
    >
      <MetricAnalysis v-if="analysisOpen" :definition-id="definitionId" />
    </ElDialog>
    <ElDialog
      v-model="runsOpen"
      title="计算运行"
      width="min(94vw, 800px)"
      append-to-body
      destroy-on-close
    >
      <MetricRuns
        v-if="runsOpen"
        :definition-id="definitionId"
        :active-version-id="detail?.active?.id"
      />
    </ElDialog>
    <ElDialog
      v-model="batchesOpen"
      title="填报批次"
      width="min(94vw, 850px)"
      append-to-body
      destroy-on-close
    >
      <MetricBatches
        v-if="batchesOpen"
        :definition-id="definitionId"
        :version-id="version?.status === 'published' ? version.id : detail?.active?.id"
      />
    </ElDialog>
    <ElDialog
      v-model="editorOpen"
      :title="editMode ? '编辑草稿' : '新建口径版本'"
      width="min(94vw, 820px)"
      append-to-body
      destroy-on-close
    >
      <MetricEditor
        v-if="editorOpen"
        :definition-id="definitionId"
        :initial="editMode ? undefined : basis"
        :version="editMode ? version : undefined"
        @saved="saved"
      />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import MetricEditor from "./editor.vue";
import MetricBatches from "./batches.vue";
import MetricRuns from "./runs.vue";
import MetricAnalysis from "./analysis.vue";
import {
  actionLabels,
  dimensions,
  directions,
  kinds,
  nullRules,
  periods,
  rounding,
  scales,
  statusLabels,
  systems,
  zeroRules,
  type Action,
  type Detail,
  type Version,
  type VersionDetail,
} from "./types";

const props = defineProps<{ definitionId: number }>();
const emit = defineEmits<{ changed: [] }>();
const path = "/metrics/" + props.definitionId;
const detail = ref<Detail>();
const versions = ref<Version[]>([]);
const historyOffset = ref(0);
const version = ref<VersionDetail>();
const selected = ref<number>();
const loading = ref(false);
const failed = ref(false);
const versionLoading = ref(false);
const versionFailed = ref(false);
const busy = ref(false);
const editorOpen = ref(false);
const batchesOpen = ref(false);
const runsOpen = ref(false);
const analysisOpen = ref(false);
const editMode = ref(false);
const basis = ref<VersionDetail>();
let sequence = 0;
let fingerprint = "";
let key = newKey();

const workflowActions = computed(() =>
  (version.value?.actions || []).filter((action): action is Action => action !== "edit")
);
const readings = computed(() => {
  const formula = version.value?.formula;
  if (!formula) return [];
  const values: [string, string | null][] = [
    [
      "类型、单位与方向",
      [kinds[formula.kind], formula.unit, directions[formula.direction]].join(" · "),
    ],
    [formula.kind === "ratio" ? "分子" : "计数对象", formula.numerator],
    ["分母", formula.denominator],
    ["纳入条件", formula.inclusion],
    ["排除条件", formula.exclusion],
    ["去重键", formula.dedupe_keys.join("、") || "无"],
    ["空值处理", nullRules[formula.nulls]],
    ["异常值处理", formula.anomalies],
    ["业务日期与时区", formula.business_date + " · " + formula.timezone],
    ["统计周期", formula.periods.map((key) => periods[key]).join("、")],
    ["组织维度", formula.dimensions.map((key) => dimensions[key]).join("、") || "全院汇总"],
    ["数据截止", formula.cutoff_rule],
    ["迟到与补报", formula.late_rule],
    ["来源及字段", formula.source_note],
    ["归属或代码映射", formula.mapping_note],
    ["目标阈值", formula.threshold],
  ];
  if (formula.kind === "ratio" && formula.zero_denominator && formula.ratio_scale) {
    values.push([
      "展示与精度",
      `${scales[formula.ratio_scale]} · ${formula.precision} 位小数 · ${rounding[formula.rounding]}`,
    ]);
    values.push(["零分母", zeroRules[formula.zero_denominator]]);
  }
  return values
    .filter(([, value]) => value !== null && value !== "")
    .map(([label, value]) => ({ label, value }));
});

function dateTime(value: string | null) {
  return value ? new Date(value).toLocaleString() : "";
}

async function load(preferred?: number) {
  loading.value = true;
  failed.value = false;
  try {
    const data = await api<Detail>(path);
    detail.value = data;
    versions.value = data.versions;
    historyOffset.value = data.versions.length;
    await loadVersion(preferred || data.working?.id || data.active?.id || data.versions[0]?.id);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function loadHistory() {
  if (loading.value || !detail.value) return;
  loading.value = true;
  try {
    const data = await api<Detail>(path, { params: { offset: historyOffset.value } });
    const known = new Set(versions.value.map((row) => row.id));
    versions.value = versions.value.concat(data.versions.filter((row) => !known.has(row.id)));
    historyOffset.value += data.versions.length;
    detail.value.has_more = data.has_more;
  } catch {
    // The request client displays the server error.
  } finally {
    loading.value = false;
  }
}

async function loadVersion(id?: number, offset = 0) {
  const current = ++sequence;
  selected.value = id;
  if (!id) {
    version.value = undefined;
    versionLoading.value = false;
    return;
  }
  versionLoading.value = true;
  versionFailed.value = false;
  try {
    const item = await api<VersionDetail>(path + "/versions/" + id, { params: { offset } });
    if (current !== sequence) return;
    if (offset && version.value?.events && item.events)
      item.events = version.value.events.concat(item.events);
    version.value = item;
    if (!versions.value.some((row) => row.id === item.id))
      versions.value = [...versions.value, item];
  } catch {
    if (current === sequence) {
      versionFailed.value = true;
      version.value = undefined;
    }
  } finally {
    if (current === sequence) versionLoading.value = false;
  }
}

async function openEditor(edit: boolean) {
  if (busy.value || versionLoading.value) return;
  editMode.value = edit;
  basis.value = undefined;
  if (!edit && detail.value?.active) {
    busy.value = true;
    try {
      basis.value =
        detail.value.active.id === version.value?.id
          ? version.value
          : await api<VersionDetail>(path + "/versions/" + detail.value.active.id);
    } catch {
      return;
    } finally {
      busy.value = false;
    }
  }
  editorOpen.value = true;
}

async function saved(id: number) {
  editorOpen.value = false;
  await load(id);
  emit("changed");
}

async function change(endpoint: string, data: object, preferred?: number) {
  const fingerprintNow = endpoint + JSON.stringify(data);
  if (fingerprintNow !== fingerprint) key = newKey();
  fingerprint = fingerprintNow;
  busy.value = true;
  try {
    const result = await api<{ id: number }>(endpoint, {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    fingerprint = "";
    await saved(preferred || result.id);
  } catch {
    // The request client displays the server error.
  } finally {
    busy.value = false;
  }
}

async function act(action: Action) {
  const current = version.value;
  if (!current || busy.value) return;
  const prompt =
    action === "submit" ? "填写样例核对范围、结果和本次送审说明" : "填写处理原因或审核依据";
  const reason = await actionReason(actionLabels[action], prompt, 600);
  if (!reason || busy.value || current.id !== selected.value) return;
  await change(
    path + "/versions/" + current.id + "/actions",
    { action, reason, revision: current.revision },
    current.id
  );
}

async function rollback() {
  const current = version.value;
  if (!current || busy.value) return;
  const reason = await actionReason(
    "发起回滚",
    "填写恢复该历史口径的依据。新版本通过两人复核并发布后生效。",
    600
  );
  if (!reason || busy.value || current.id !== selected.value) return;
  await change(path + "/rollback", { version_id: current.id, reason });
}
onMounted(() => void load());
</script>

<style scoped>
.detail h3,
.detail h4 {
  margin: 0.75rem 0 0.5rem;
}
.detail p {
  margin: 0.5rem 0;
  overflow-wrap: anywhere;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.5rem;
}
.actions :deep(.el-button) {
  margin: 0;
}
.actions :deep(.el-select) {
  width: min(100%, 17rem);
}
.formula {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  gap: 0.4rem 0.9rem;
}
.formula div {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.45rem 0;
}
.formula dt {
  font-weight: 600;
}
.formula dd {
  margin: 0.2rem 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.events {
  list-style: none;
  margin: 0;
  padding: 0;
}
.events li {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.45rem 0;
}
</style>
