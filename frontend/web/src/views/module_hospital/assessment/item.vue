<template>
  <section v-loading="loading" class="item">
    <p v-if="failed" role="alert">条目加载失败。<ElButton link @click="load()">重试</ElButton></p>
    <template v-if="detail">
      <h3>{{ detail.title }}</h3>
      <div class="actions">
        <ElTag :type="detail.material_state === 'ready' ? 'success' : 'warning'">{{
          materialLabels[detail.material_state]
        }}</ElTag>
        <span v-if="detail.missing.length"
          >{{ detail.missing.length }} 项必备要求或替代组缺少可见的已确认材料</span
        >
      </div>
      <div class="actions">
        <ElButton type="primary" @click="workflowOpen = true">{{
          isInspection ? "自查填报与指标" : "自评填报与指标"
        }}</ElButton>
        <ElButton @click="issuesOpen = true">{{
          isInspection ? "巡查发现与整改" : "评审差距与整改"
        }}</ElButton>
        <ElButton @click="clauseOpen = true">条目材料与原文问答</ElButton>
      </div>
      <details v-if="detail.source.sheet || detail.source.path" class="source">
        <summary>标准原文与来源</summary>
        <p>
          {{ detail.source.sheet }} ·
          {{
            detail.source.rows
              ? "源行 " + detail.source.rows.join("、")
              : "第 " + detail.source.row + " 行"
          }}
          {{ detail.source.starred ? " · 星标要点" : "" }}
        </p>
        <p v-if="detail.source.path" class="source-path">{{ detail.source.path }}</p>
        <dl v-if="indicatorFields.length" class="metadata">
          <template v-for="[key, value] in indicatorFields" :key="key"
            ><dt>{{ key }}</dt>
            <dd>{{ value }}</dd></template
          >
        </dl>
      </details>
      <dl v-if="detail.responsibilities" class="metadata responsibilities">
        <dt>主责</dt>
        <dd>{{ personName(detail.responsibilities.primary_id) }}</dd>
        <dt>协同顺序</dt>
        <dd>
          {{ detail.responsibilities.collaborator_ids.map(personName).join(" → ") || "未指定" }}
        </dd>
        <dt>审核</dt>
        <dd>{{ personName(detail.responsibilities.reviewer_id) }}</dd>
        <dt>替补审核</dt>
        <dd>
          {{ personName(detail.responsibilities.substitute_id)
          }}{{ detail.responsibilities.substitute_active ? " · 已启用" : "" }}
        </dd>
        <dt>汇总顺序</dt>
        <dd>{{ detail.responsibilities.submission_order }}</dd>
        <dt>办理时限</dt>
        <dd>{{ detail.responsibilities.due_on }}</dd>
      </dl>
      <p v-else>待分派责任人员。</p>
      <ElButton
        v-if="
          detail.can_replace_reviewer &&
          detail.responsibilities?.substitute_id &&
          !detail.responsibilities.substitute_active
        "
        :disabled="saving"
        @click="enableSubstitute"
        >启用替补审核</ElButton
      >

      <div class="actions">
        <h4>材料要求</h4>
        <ElButton
          v-if="detail.can_manage"
          link
          type="primary"
          @click="newRequirement = !newRequirement"
          >新增要求</ElButton
        >
      </div>
      <ElForm
        v-if="newRequirement"
        label-position="top"
        :disabled="saving"
        @submit.prevent="addRequirement"
      >
        <ElFormItem label="材料名称"><ElInput v-model="rule.title" maxlength="150" /></ElFormItem>
        <ElFormItem label="材料类别"
          ><ElRadioGroup v-model="ruleKind"
            ><ElRadioButton value="required">必备</ElRadioButton
            ><ElRadioButton value="alternative">可替代</ElRadioButton></ElRadioGroup
          ></ElFormItem
        >
        <ElFormItem v-if="ruleKind === 'alternative'" label="替代组名称（同组任选一项）"
          ><ElInput v-model="rule.choice_group" maxlength="80"
        /></ElFormItem>
        <div class="actions">
          <ElFormItem label="要求覆盖起始日"
            ><ElDatePicker v-model="rule.valid_from" type="date" value-format="YYYY-MM-DD"
          /></ElFormItem>
          <ElFormItem label="要求覆盖截止日"
            ><ElDatePicker v-model="rule.valid_until" type="date" value-format="YYYY-MM-DD"
          /></ElFormItem>
        </div>
        <ElFormItem label="适用院区"
          ><ElSelect v-model="rule.campus_id" clearable placeholder="不限院区">
            <ElOption
              v-for="campus in campuses"
              :key="campus.id"
              :value="campus.id"
              :label="campus.name"
            /> </ElSelect
        ></ElFormItem>
        <ElButton native-type="submit" type="primary" :loading="saving">保存材料要求</ElButton>
      </ElForm>
      <p v-if="!detail.requirements.length">本条目暂无材料要求。</p>
      <article v-for="requirement in detail.requirements" :key="requirement.id" class="requirement">
        <div class="actions">
          <strong>{{ requirement.title }}</strong>
          <ElTag size="small" effect="plain">{{
            requirement.choice_group ? "替代组 · " + requirement.choice_group : "必备"
          }}</ElTag>
          <span>{{ requirement.covered ? "已有确认材料" : "缺少确认材料" }}</span>
          <ElButton
            v-if="detail.can_edit"
            link
            type="primary"
            :disabled="saving"
            @click="chooseRequirement(requirement.id)"
            >选取档案证据</ElButton
          >
          <ElButton v-if="detail.can_edit" link :disabled="saving" @click="suggest(requirement.id)"
            >材料建议</ElButton
          >
        </div>
        <p v-if="requirement.valid_from || requirement.valid_until || requirement.campus_id">
          {{ requirement.valid_from || "起始日不限" }} 至
          {{ requirement.valid_until || "截止日不限" }}
          {{ requirement.campus_id ? " · " + campusName(requirement.campus_id) : "" }}
        </p>
        <ul v-if="requirement.evidence.length" class="evidence">
          <li v-for="reference in requirement.evidence" :key="reference.id">
            <div class="actions">
              <span>{{
                reference.source
                  ? reference.source.title + " · 第 " + reference.source.version_no + " 版"
                  : "证据来源当前不可访问"
              }}</span>
              <ElTag size="small" effect="plain">{{ evidenceLabels[reference.status] }}</ElTag>
              <ElButton
                v-if="reference.source"
                link
                @click="openSource(reference.source.version_id)"
                >打开来源</ElButton
              >
              <ElButton
                v-if="
                  detail.can_curate_knowledge &&
                  reference.status === 'confirmed' &&
                  reference.source
                "
                link
                @click="curate(reference)"
                >提交知识审核</ElButton
              >
              <ElButton
                v-if="reference.can_review"
                link
                type="primary"
                :disabled="saving"
                @click="review(reference, 'confirm')"
                >确认材料</ElButton
              >
              <ElButton
                v-if="reference.can_review"
                link
                :disabled="saving"
                @click="review(reference, 'discard')"
                >退回材料</ElButton
              >
            </div>
            <p v-if="reference.source?.location">{{ reference.source.location.page_label }}</p>
            <p v-if="reference.reason">支撑理由 {{ reference.reason }}</p>
          </li>
        </ul>
      </article>

      <h4>本轮自评结论草稿</h4>
      <ElForm
        v-if="detail.can_edit"
        label-position="top"
        :disabled="saving"
        @submit.prevent="saveConclusion"
      >
        <ElFormItem label="结论"
          ><ElSelect v-model="conclusion" clearable placeholder="未评估">
            <ElOption
              v-for="(label, code) in conclusionLabels"
              :key="code"
              :label="label"
              :value="code"
            /> </ElSelect
        ></ElFormItem>
        <ElFormItem label="结论依据"
          ><ElInput v-model="conclusionNote" type="textarea" maxlength="500"
        /></ElFormItem>
        <ElButton native-type="submit" :loading="saving">保存结论草稿</ElButton>
      </ElForm>
      <p v-else>
        {{ detail.conclusion ? conclusionLabels[detail.conclusion] : "未评估"
        }}{{ detail.conclusion_note ? " · " + detail.conclusion_note : "" }}
      </p>
    </template>
    <ElDialog
      v-model="workflowOpen"
      :title="isInspection ? '自查填报与指标' : '自评填报与指标'"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <AssessmentItemWorkflow v-if="workflowOpen" :path="path" @change="workflowChanged" />
    </ElDialog>
    <ElDialog
      v-model="issuesOpen"
      :title="isInspection ? '巡查发现与整改' : '评审差距与整改'"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <AssessmentIssues
        v-if="issuesOpen"
        :round-path="roundPath"
        :node-id="nodeId"
        :people-path="peoplePath"
        :inspection="isInspection"
        :can-manage="canManageIssues"
      />
    </ElDialog>
    <ElDialog
      v-model="suggestionsOpen"
      title="材料检索建议"
      append-to-body
      width="min(94vw, 640px)"
      destroy-on-close
    >
      <div v-loading="suggestionsLoading">
        <p v-if="!suggestionsLoading && !suggestions.length">暂无匹配材料，可使用档案检索。</p>
        <ul v-else class="evidence">
          <li v-for="record in suggestions" :key="record.version_id">
            <div class="actions">
              <span
                >{{ record.title }} · 第 {{ record.version_no }} 版 · 匹配 {{ record.match }}</span
              >
              <ElButton link type="primary" @click="useSuggestion(record)">选为候选</ElButton>
            </div>
          </li>
        </ul>
      </div>
    </ElDialog>
    <ElDialog
      v-model="clauseOpen"
      title="条目材料与原文问答"
      append-to-body
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <ClauseMaterial v-if="clauseOpen" :path="path" @source="openSource" />
    </ElDialog>
    <ElDialog
      :model-value="!!knowledgeSeed"
      title="提交知识审核"
      append-to-body
      width="min(94vw, 620px)"
      destroy-on-close
      @close="knowledgeSeed = undefined"
    >
      <KnowledgeForm
        v-if="knowledgeSeed"
        :path="roundPath.replace(/\/rounds\/\d+$/, '/knowledge')"
        :seed="knowledgeSeed"
        @done="knowledgeSubmitted"
      />
    </ElDialog>
    <EvidencePicker v-model="pickerOpen" @select="chooseEvidence" />
    <ElDialog
      v-model="evidenceOpen"
      title="提交材料证据"
      append-to-body
      width="min(94vw, 560px)"
      destroy-on-close
    >
      <ElForm v-if="candidate" label-position="top" @submit.prevent="submitEvidence">
        <p>
          {{ candidate.title }} · 第 {{ candidate.version_no }} 版{{
            candidate.page_label ? " · " + candidate.page_label : ""
          }}
        </p>
        <ElFormItem label="支撑理由"
          ><ElInput v-model="support" maxlength="250" type="textarea"
        /></ElFormItem>
        <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!support.trim()"
          >提交待审核材料</ElButton
        >
      </ElForm>
    </ElDialog>
    <ElDialog
      v-model="sourceOpen"
      title="证据来源"
      append-to-body
      width="min(94vw, 720px)"
      destroy-on-close
    >
      <template v-if="sourceDetail">
        <strong>{{ sourceDetail.title }} · 第 {{ sourceDetail.version_no }} 版</strong>
        <ArchiveDelivery
          v-if="sourceDetail.can_preview || sourceDetail.can_download"
          :resource-id="sourceDetail.resource_id"
          :can-preview="sourceDetail.can_preview"
          :can-download="sourceDetail.can_download"
        />
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { inject, computed, defineAsyncComponent, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, newKey } from "../archive/intake";
import EvidencePicker from "../archive/evidence-picker.vue";
import AssessmentIssues from "./issues.vue";
import AssessmentItemWorkflow from "./item-workflow.vue";
import { portalLinks } from "../portal-links";
import ClauseMaterial from "./clause-material.vue";
import KnowledgeForm from "./knowledge-form.vue";
import type { EvidenceSource } from "../archive/search-types";
import {
  materialLabels,
  type BusinessType,
  type MaterialState,
  type Node,
  type Person,
} from "./types";

const ArchiveDelivery = defineAsyncComponent(() => import("../archive/delivery.vue"));
type Status = "candidate" | "confirmed" | "discarded";
type Reference = {
  id: number;
  reason: string | null;
  status: Status;
  can_review: boolean;
  source: {
    version_id: number;
    version_no: number;
    title: string;
    location: { page_label: string } | null;
  } | null;
};
type Requirement = {
  id: number;
  title: string;
  choice_group: string | null;
  valid_from: string | null;
  valid_until: string | null;
  campus_id: number | null;
  evidence: Reference[];
  covered: boolean;
};
type Detail = Node & {
  source: {
    sheet?: string;
    row?: number;
    rows?: number[];
    path?: string;
    starred?: boolean;
    fields?: Record<string, unknown>;
  };
  material_state: MaterialState;
  missing: { type: string; key: string | number }[];
  requirements: Requirement[];
  people: Person[];
  can_manage: boolean;
  can_curate_knowledge?: boolean;
  can_replace_reviewer?: boolean;
  can_edit: boolean;
  conclusion: string | null;
  conclusion_note: string | null;
};
type Suggestion = EvidenceSource & { match: string };
type SourceDetail = {
  title: string;
  version_no: number;
  resource_id: number;
  can_preview: boolean;
  can_download: boolean;
};
const props = defineProps<{
  path: string;
  businessType: BusinessType;
  campuses: Person[];
  roundPath: string;
  nodeId: number;
  peoplePath: string;
  canManageIssues: boolean;
}>();
const emit = defineEmits<{ change: [] }>();
const links = inject(portalLinks);
const isInspection = props.businessType === "LARGE_HOSPITAL_INSPECTION";
const workflowOpen = ref(false);
const issuesOpen = ref(false);
const detail = ref<Detail>();
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
const newRequirement = ref(false);
const ruleKind = ref<"required" | "alternative">("required");
const rule = reactive({
  title: "",
  choice_group: "",
  valid_from: "",
  valid_until: "",
  campus_id: undefined as number | undefined,
});
const currentRequirement = ref<number>();
const pickerOpen = ref(false);
const evidenceOpen = ref(false);
const sourceOpen = ref(false);
const clauseOpen = ref(false);
const knowledgeSeed = ref<{
  roundId: number;
  nodeId: number;
  evidenceId: number;
  sourceTitle: string;
}>();
const suggestionsOpen = ref(false);
const suggestionsLoading = ref(false);
const suggestions = ref<Suggestion[]>([]);
const sourceDetail = ref<SourceDetail>();
const candidate = ref<EvidenceSource>();
const support = ref("");
const conclusion = ref<string | null>();
const conclusionNote = ref("");
let evidenceKey: { value: string; key: string } | undefined;
const evidenceLabels: Record<Status, string> = {
  candidate: "待审核",
  confirmed: "已确认",
  discarded: "已退回",
};
const inspectionLabels: Record<string, string> = {
  A: "A",
  "B+": "B+",
  B: "B",
  "B-": "B-",
  C: "C",
  not_applicable: "不适用",
};
const accreditationLabels: Record<string, string> = {
  compliant: "符合",
  gap: "有差距",
  non_compliant: "不符合",
  not_applicable: "不适用",
};
const conclusionLabels =
  props.businessType === "LARGE_HOSPITAL_INSPECTION" ? inspectionLabels : accreditationLabels;
const indicatorFields = computed(() =>
  Object.entries(detail.value?.source.fields || {}).filter(
    ([key, value]) =>
      [
        "部分",
        "章节",
        "一级指标",
        "二级指标",
        "计量单位",
        "分子",
        "分母",
        "指标导向",
        "指标分类",
        "指标类型",
      ].includes(key) && value != null
  )
);
function personName(id?: number | null) {
  return id ? detail.value?.people.find((person) => person.id === id)?.name || "#" + id : "未指定";
}
function campusName(id: number) {
  return props.campuses.find((campus) => campus.id === id)?.name || "院区 #" + id;
}

async function load({ conclusion: refreshConclusion = true } = {}) {
  loading.value = true;
  failed.value = false;
  try {
    const row = await api<Detail>(props.path);
    detail.value = row;
    if (refreshConclusion) {
      conclusion.value = row.conclusion;
      conclusionNote.value = row.conclusion_note || "";
    }
  } catch {
    detail.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function update(operation: () => Promise<unknown>, preserveConclusion = true) {
  if (saving.value || loading.value) return false;
  saving.value = true;
  try {
    await operation();
    await load({ conclusion: !preserveConclusion });
    emit("change");
    return true;
  } catch {
    await load({ conclusion: false });
    return false;
  } finally {
    saving.value = false;
  }
}
async function addRequirement() {
  const row = detail.value;
  if (
    !row ||
    !rule.title.trim() ||
    (ruleKind.value === "alternative" && !rule.choice_group.trim())
  ) {
    ElMessage.warning("请填写材料名称和适用的替代组。");
    return;
  }
  if (
    await update(() =>
      api(props.path + "/materials", {
        method: "post",
        data: {
          revision: row.revision,
          title: rule.title.trim(),
          choice_group: ruleKind.value === "alternative" ? rule.choice_group.trim() : null,
          valid_from: rule.valid_from || null,
          valid_until: rule.valid_until || null,
          campus_id: rule.campus_id || null,
        },
      })
    )
  ) {
    newRequirement.value = false;
    Object.assign(rule, {
      title: "",
      choice_group: "",
      valid_from: "",
      valid_until: "",
      campus_id: undefined,
    });
  }
}
async function saveConclusion() {
  const row = detail.value;
  if (!row) return;
  if (conclusion.value && !conclusionNote.value.trim()) {
    ElMessage.warning("请填写结论依据。");
    return;
  }
  if (
    await update(
      () =>
        api(props.path + "/conclusion", {
          method: "put",
          data: {
            revision: row.revision,
            conclusion: conclusion.value || null,
            note: conclusionNote.value.trim(),
          },
        }),
      false
    )
  )
    ElMessage.success("已保存结论草稿");
}
function chooseRequirement(id: number) {
  currentRequirement.value = id;
  pickerOpen.value = true;
}
async function suggest(id: number) {
  if (suggestionsLoading.value) return;
  currentRequirement.value = id;
  suggestions.value = [];
  suggestionsOpen.value = true;
  suggestionsLoading.value = true;
  try {
    suggestions.value = await api<Suggestion[]>(`${props.path}/materials/${id}/suggestions`);
  } catch {
    // The request client displays the error.
  } finally {
    suggestionsLoading.value = false;
  }
}
function useSuggestion(source: Suggestion) {
  suggestionsOpen.value = false;
  chooseEvidence(source);
}
function chooseEvidence(source: EvidenceSource) {
  candidate.value = source;
  support.value = "";
  evidenceKey = undefined;
  evidenceOpen.value = true;
}
async function submitEvidence() {
  if (!candidate.value || !currentRequirement.value || !support.value.trim()) return;
  const data = {
    source_version_id: candidate.value.version_id,
    chunk_key: candidate.value.chunk_key,
    reason: support.value.trim(),
  };
  const value = JSON.stringify(data);
  if (evidenceKey?.value !== value) evidenceKey = { value, key: newKey() };
  const saved = await update(() =>
    api(`${props.path}/materials/${currentRequirement.value}/evidence`, {
      method: "post",
      data,
      headers: { "Idempotency-Key": evidenceKey?.key },
    })
  );
  if (saved) evidenceOpen.value = false;
}
async function review(reference: Reference, decision: "confirm" | "discard") {
  await update(() =>
    api(`${props.path}/evidence/${reference.id}/decision`, { method: "post", data: { decision } })
  );
}
async function enableSubstitute() {
  const row = detail.value;
  if (!row) return;
  const reason = await ElMessageBox.prompt("填写启用替补审核的原因", "启用替补", {
    inputType: "textarea",
    inputValidator: (text) => (!!text?.trim() && text.trim().length <= 250) || "请输入 1 至 250 字",
  }).catch(() => null);
  if (reason)
    await update(() =>
      api(props.path + "/substitute", {
        method: "post",
        data: { revision: row.revision, reason: reason.value.trim() },
      })
    );
}
async function workflowChanged() {
  await load({ conclusion: false });
  emit("change");
}

async function openSource(versionId: number) {
  if (links) {
    links.archive(versionId);
    return;
  }
  sourceDetail.value = await api<SourceDetail>(`/archive-versions/${versionId}`);
  sourceOpen.value = true;
}

function curate(reference: Reference) {
  if (!reference.source || !detail.value) return;
  const roundId = Number(props.roundPath.split("/").at(-1));
  if (!roundId) return;
  knowledgeSeed.value = {
    roundId,
    nodeId: detail.value.id,
    evidenceId: reference.id,
    sourceTitle: reference.source.title,
  };
}

function knowledgeSubmitted() {
  knowledgeSeed.value = undefined;
  ElMessage.success("已提交知识审核");
}
onMounted(() => void load());
</script>

<style scoped>
.item {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
h3,
h4,
p {
  margin: 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.source > summary {
  cursor: pointer;
}
.source p {
  margin-top: 0.35rem;
}
.source-path {
  white-space: pre-wrap;
}
.metadata {
  display: grid;
  grid-template-columns: minmax(4rem, max-content) 1fr;
  gap: 0.25rem 0.65rem;
  margin: 0;
}
.metadata dd {
  margin: 0;
}
.requirement {
  display: grid;
  gap: 0.4rem;
  padding: 0.65rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
}
.evidence {
  margin: 0;
  padding-left: 1.2rem;
}
.evidence li {
  margin-top: 0.35rem;
}
.evidence p {
  margin-top: 0.2rem;
}
</style>
