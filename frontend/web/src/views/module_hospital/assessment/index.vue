<template>
  <section class="assessment" v-loading="loading">
    <div class="toolbar">
      <ElSelect
        v-model="projectId"
        class="project"
        aria-label="项目"
        placeholder="选择项目"
        @change="openProject"
      >
        <ElOption
          v-for="project in projects"
          :key="project.id"
          :label="project.title"
          :value="project.id"
        />
      </ElSelect>
      <ElButton v-if="projectMore" link @click="loadProjects(projects.length)">更多项目</ElButton>
      <ElButton @click="showStandards">标准版本</ElButton>
      <ElButton v-if="options?.can_create" type="primary" @click="showProjectForm"
        >新建立项</ElButton
      >
      <ElButton @click="openReminders">站内催办</ElButton>
    </div>
    <p v-if="failed" role="alert">
      工作台加载失败。<ElButton link @click="initialize">重试</ElButton>
    </p>
    <p v-else-if="!detail && !loading">请选择项目，或新建立项。</p>
    <template v-if="detail && round">
      <p class="project-meta">
        <strong>{{ detail.standard.title }}</strong> · {{ detail.standard.version }} ·
        {{ detail.trial ? "试用项目" : "正式项目" }} · 第 {{ round.number }} 轮 · 截止
        {{ round.cutoff }} · 项目资源 #{{ detail.resource_id }}
      </p>
      <div class="toolbar">
        <ElTag>{{ roundStates[round.status] }}</ElTag>
        <ElButton @click="roundReviewOpen = true">轮次提交与复核</ElButton>
        <ElButton v-if="detail.can_manage" @click="newRoundOpen = true">新建轮次</ElButton>
        <ElButton
          v-if="detail.rounds?.some((entry) => entry.status === 'reviewed')"
          @click="reportOpen = true"
          >轮次定稿与比较</ElButton
        >
        <ElButton @click="mappingOpen = true">跨标准版本对照</ElButton>
        <ElButton @click="knowledgeOpen = true">项目知识库与广场</ElButton>
        <ElButton v-if="round.status === 'reviewed'" @click="dossierOpen = true">应评材料</ElButton>
        <ElButton @click="issuesOpen = true">{{
          isInspection ? "巡查发现与整改" : "评审差距与整改"
        }}</ElButton>
      </div>
      <div v-if="detail.rounds && detail.rounds.length > 1" class="toolbar">
        <ElSelect v-model="roundId" aria-label="自评轮次" class="project" @change="changeRound">
          <ElOption
            v-for="entry in detail.rounds"
            :key="entry.id"
            :label="'第 ' + entry.number + ' 轮'"
            :value="entry.id"
          />
        </ElSelect>
      </div>
      <ElForm class="toolbar" @submit.prevent="search">
        <ElInput
          v-model="keyword"
          clearable
          maxlength="100"
          :placeholder="isInspection ? '搜索巡查要点' : '搜索条款或指标'"
          class="keyword"
        />
        <ElButton native-type="submit">搜索</ElButton>
        <ElRadioGroup v-model="filter" @change="resetNodes">
          <ElRadioButton value="tree">标准层级</ElRadioButton>
          <ElRadioButton value="assigned">汇总顺序</ElRadioButton>
          <ElRadioButton value="gaps">材料缺口</ElRadioButton>
        </ElRadioGroup>
      </ElForm>
      <div v-if="filter === 'tree' && !appliedKeyword" class="toolbar path">
        <ElButton link @click="changeBranch(-1)">全部章节</ElButton>
        <ElButton
          v-for="(branch, index) in path"
          :key="branch.id"
          link
          @click="changeBranch(index)"
          >{{ branch.title }}</ElButton
        >
      </div>
      <div v-if="detail.can_manage && round.status === 'preparation'" class="toolbar">
        <ElButton :disabled="!selected.size" @click="showAssignment"
          >批量分派（{{ selected.size }}）</ElButton
        >
        <ElButton :disabled="!selected.size" @click="remind">催办</ElButton>
        <ElButton v-if="selected.size" link @click="selected.clear()">取消选择</ElButton>
      </div>
      <p v-if="nodesFailed" role="alert">
        条目加载失败。<ElButton link @click="loadNodes(offset)">重试</ElButton>
      </p>
      <ul v-else v-loading="nodesLoading" class="records">
        <li v-for="node in nodes" :key="node.id">
          <ElCheckbox
            v-if="node.actionable && detail.can_manage && round.status === 'preparation'"
            :model-value="selected.has(node.id)"
            :aria-label="'选择 ' + node.title"
            @change="toggle(node)"
          />
          <div>
            <ElButton
              v-if="!node.actionable"
              link
              type="primary"
              class="wrap"
              @click="openBranch(node)"
              >{{ node.title }}</ElButton
            >
            <template v-else>
              <ElButton link type="primary" class="wrap" @click="nodeId = node.id"
                >{{ node.code ? node.code + " · " : "" }}{{ node.title }}</ElButton
              >
              <p>
                {{ node.workflow_state ? itemStates[node.workflow_state] : "" }}
                {{ node.material_state ? " · " + materialLabels[node.material_state] : "" }}
                <span v-if="node.responsibilities">
                  · 汇总顺序 {{ node.responsibilities.submission_order }} ·
                  {{ node.responsibilities.due_on }} 截止</span
                >
              </p>
            </template>
          </div>
        </li>
      </ul>
      <p v-if="!nodes.length && !nodesLoading && !nodesFailed">没有符合条件的条目。</p>
      <div class="toolbar">
        <ElButton :disabled="!offset || nodesLoading" @click="loadNodes(offset - 50)"
          >上一页</ElButton
        >
        <ElButton :disabled="!more || nodesLoading" @click="loadNodes(offset + 50)"
          >下一页</ElButton
        >
      </div>
    </template>

    <ElDialog v-model="newRoundOpen" title="新建轮次" width="min(94vw, 720px)" destroy-on-close>
      <NewRound
        v-if="newRoundOpen && detail"
        :path="`${base}/projects/${detail.id}`"
        :rounds="detail.rounds || []"
        @created="roundCreated"
      />
    </ElDialog>
    <ElDialog v-model="reportOpen" title="轮次定稿与比较" width="min(94vw, 960px)" destroy-on-close>
      <RoundReport
        v-if="reportOpen && detail"
        :path="`${base}/projects/${detail.id}`"
        :rounds="detail.rounds || []"
        :current-id="roundId"
      />
    </ElDialog>
    <ElDialog v-model="dossierOpen" title="应评材料" width="min(94vw, 840px)" destroy-on-close>
      <AssessmentDossier
        v-if="dossierOpen && roundPath && detail && round"
        :path="`${base}/projects/${detail.id}`"
        :round="round"
      />
    </ElDialog>
    <ElDialog
      v-model="mappingOpen"
      title="跨标准版本对照"
      width="min(94vw, 900px)"
      destroy-on-close
    >
      <StandardMapping
        v-if="mappingOpen && detail"
        :base="base + '/projects'"
        :project="detail"
        :projects="projects"
      />
    </ElDialog>
    <ElDialog
      v-model="knowledgeOpen"
      title="项目知识库与广场"
      width="min(94vw, 860px)"
      destroy-on-close
    >
      <AssessmentKnowledge
        v-if="knowledgeOpen && detail"
        :path="`${base}/projects/${detail.id}/knowledge`"
      />
    </ElDialog>

    <ElDialog v-model="standardOpen" title="标准版本" width="min(94vw, 720px)" destroy-on-close>
      <div v-loading="standardsLoading">
        <div class="toolbar">
          <ElSelect
            v-model="selectedStandard"
            placeholder="查看版本来源"
            class="project"
            aria-label="标准版本"
            @change="loadStandardDetail"
          >
            <ElOption
              v-for="standard in standards"
              :key="standard.id"
              :label="standard.title + ' · ' + standard.version"
              :value="standard.id"
            />
          </ElSelect>
          <ElButton v-if="standardMore" link @click="loadStandards(standards.length)"
            >更多版本</ElButton
          >
          <ElButton v-if="options?.can_import" type="primary" @click="importOpen = !importOpen"
            >导入新版本</ElButton
          >
        </div>
        <template v-if="standardDetail">
          <p>
            <strong>{{ standardDetail.title }}</strong> · {{ standardDetail.version }} ·
            {{ standardDetail.released_at ? "已确认" : "候选版本" }}
          </p>
          <p>来源 {{ standardDetail.source_name }} · {{ standardDetail.source_note }}</p>
          <p v-if="standardDetail.release_note">确认依据 {{ standardDetail.release_note }}</p>
          <ul v-if="diagnosticEntries.length">
            <li v-for="entry in diagnosticEntries" :key="entry.name">
              {{ entry.name }} · {{ entry.items }} 条
            </li>
          </ul>
          <details v-if="standardDetail.diagnostics?.rating_notes?.length">
            <summary>巡查判定原文说明</summary>
            <p v-for="(note, index) in standardDetail.diagnostics.rating_notes" :key="index">
              {{ note }}
            </p>
          </details>
          <p v-if="standardDetail.diagnostics?.unlabelled_cells?.length">
            待核对无表头单元格 {{ standardDetail.diagnostics.unlabelled_cells.join("、") }}
          </p>
          <ElButton
            v-if="options?.can_import && !standardDetail.released_at"
            :disabled="saving"
            @click="release"
            >确认标准版本</ElButton
          >
        </template>
        <ElForm
          v-if="importOpen"
          label-position="top"
          :disabled="saving"
          @submit.prevent="importStandard"
        >
          <ElFormItem label="标准名称"
            ><ElInput v-model="standardForm.title" maxlength="150"
          /></ElFormItem>
          <ElFormItem label="版本号"
            ><ElInput v-model="standardForm.version" maxlength="80"
          /></ElFormItem>
          <ElFormItem label="来源或适用范围说明"
            ><ElInput v-model="standardForm.source_note" type="textarea" maxlength="500"
          /></ElFormItem>
          <ElFormItem :label="isInspection ? '巡查工作表（DOCX）' : '等级评审指标（XLSX）'">
            <input
              type="file"
              :accept="isInspection ? '.docx' : '.xlsx'"
              @change="setStandardFile"
            />
          </ElFormItem>
          <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!standardFile"
            >导入候选版本</ElButton
          >
        </ElForm>
      </div>
    </ElDialog>

    <ElDialog v-model="projectOpen" title="新建立项" width="min(94vw, 560px)" destroy-on-close>
      <ElForm label-position="top" :disabled="saving" @submit.prevent="createProject">
        <ElFormItem label="项目名称"
          ><ElInput v-model="projectForm.title" maxlength="150"
        /></ElFormItem>
        <ElFormItem label="固定标准版本">
          <ElSelect v-model="projectForm.standard_id" filterable>
            <ElOption
              v-for="standard in standards"
              :key="standard.id"
              :label="standard.title + ' · ' + standard.version"
              :value="standard.id"
              :disabled="!projectForm.trial && !standard.released_at"
            />
          </ElSelect>
          <ElButton v-if="standardMore" link @click="loadStandards(standards.length)"
            >更多版本</ElButton
          >
        </ElFormItem>
        <ElFormItem label="归属科室"
          ><ElSelect v-model="projectForm.owner_dept_id" filterable>
            <ElOption
              v-for="dept in options?.departments"
              :key="dept.id"
              :label="dept.name"
              :value="dept.id"
            /> </ElSelect
        ></ElFormItem>
        <ElFormItem label="适用院区"
          ><ElSelect v-model="projectForm.campus_ids" multiple>
            <ElOption
              v-for="campus in options?.campuses"
              :key="campus.id"
              :label="campus.name"
              :value="campus.id"
            /> </ElSelect
        ></ElFormItem>
        <ElFormItem label="密级"
          ><ElSelect v-model="projectForm.classification">
            <ElOption label="普通" :value="0" /><ElOption label="内部" :value="1" /><ElOption
              label="高敏感"
              :value="2"
            /> </ElSelect
        ></ElFormItem>
        <ElFormItem label="首轮数据截止日"
          ><ElDatePicker v-model="projectForm.cutoff" type="date" value-format="YYYY-MM-DD"
        /></ElFormItem>
        <ElCheckbox v-model="projectForm.trial">试用项目（可使用候选标准）</ElCheckbox>
        <div class="toolbar">
          <ElButton type="primary" native-type="submit" :loading="saving">创建项目</ElButton>
        </div>
      </ElForm>
    </ElDialog>

    <ElDialog
      v-model="assignmentOpen"
      title="批量分派责任"
      width="min(94vw, 620px)"
      destroy-on-close
    >
      <ElForm label-position="top" :disabled="saving" @submit.prevent="assign">
        <div class="toolbar">
          <ElInput
            v-model="peopleKeyword"
            placeholder="姓名或账号"
            maxlength="64"
            class="keyword"
          />
          <ElButton @click="findPeople(0)">查找</ElButton>
          <ElButton v-if="peopleAfter !== null" @click="findPeople(peopleAfter)">更多人员</ElButton>
        </div>
        <ElFormItem label="主责"
          ><ElSelect v-model="roles.primary_id" filterable
            ><ElOption
              v-for="person in people"
              :key="person.id"
              :label="person.name"
              :value="person.id" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="协同（按选择顺序）"
          ><ElSelect v-model="roles.collaborator_ids" multiple :multiple-limit="10" filterable
            ><ElOption
              v-for="person in people"
              :key="person.id"
              :label="person.name"
              :value="person.id" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="材料审核"
          ><ElSelect v-model="roles.reviewer_id" filterable
            ><ElOption
              v-for="person in people"
              :key="person.id"
              :label="person.name"
              :value="person.id" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="替补审核"
          ><ElSelect v-model="roles.substitute_id" filterable clearable
            ><ElOption
              v-for="person in people"
              :key="person.id"
              :label="person.name"
              :value="person.id" /></ElSelect
        ></ElFormItem>
        <ElFormItem label="起始汇总顺序"
          ><ElInputNumber v-model="roles.submission_order" :min="1" :max="10000"
        /></ElFormItem>
        <ElFormItem label="办理时限"
          ><ElDatePicker v-model="roles.due_on" type="date" value-format="YYYY-MM-DD"
        /></ElFormItem>
        <ElButton type="primary" native-type="submit" :loading="saving">保存分派</ElButton>
      </ElForm>
    </ElDialog>

    <ElDialog
      v-model="itemOpen"
      :title="isInspection ? '巡查要点' : '评审条款'"
      width="min(95vw, 860px)"
      destroy-on-close
    >
      <AssessmentItem
        v-if="itemOpen && nodeId && roundPath && detail"
        :key="roundPath + ':' + nodeId"
        :path="roundPath + '/nodes/' + nodeId"
        :round-path="roundPath"
        :node-id="nodeId"
        :people-path="`${base}/projects/${detail.id}/people`"
        :can-manage-issues="!!detail.can_manage"
        :business-type="businessType"
        :campuses="detail.campuses || []"
        @change="refreshNode"
      />
    </ElDialog>
    <ElDialog
      v-model="roundReviewOpen"
      title="轮次提交与复核"
      width="min(94vw, 680px)"
      destroy-on-close
    >
      <AssessmentRoundWorkflow
        v-if="roundReviewOpen && roundPath && detail"
        :key="roundPath"
        :path="roundPath"
        :reviewers-path="`${base}/projects/${detail.id}/round-reviewers`"
        @change="roundChanged"
      />
    </ElDialog>
    <ElDialog
      v-model="issuesOpen"
      :title="isInspection ? '巡查发现与整改' : '评审差距与整改'"
      width="min(94vw, 740px)"
      destroy-on-close
    >
      <AssessmentIssues
        v-if="issuesOpen && roundPath && detail"
        :key="roundPath"
        :round-path="roundPath"
        :people-path="`${base}/projects/${detail.id}/people`"
        :inspection="isInspection"
      />
    </ElDialog>
    <ElDialog v-model="remindersOpen" title="站内催办" width="min(94vw, 620px)" destroy-on-close>
      <ElCheckbox v-model="unread" @change="loadReminders(0)">仅未读</ElCheckbox>
      <p v-if="!reminders.length">暂无催办。</p>
      <ul v-else class="records">
        <li v-for="notice in reminders" :key="notice.id">
          <div>
            <strong v-if="notice.title">{{ notice.title }}</strong>
            <p>{{ notice.reason }} · {{ new Date(notice.delivered_at).toLocaleString() }}</p>
          </div>
          <ElButton
            v-if="notice.project_id || !notice.read_at"
            link
            type="primary"
            @click="readNotice(notice)"
            >{{ notice.project_id ? "打开条目" : "标为已读" }}</ElButton
          >
        </li>
      </ul>
      <div class="toolbar">
        <ElButton :disabled="!noticeOffset" @click="loadReminders(noticeOffset - 50)"
          >上一页</ElButton
        >
        <ElButton :disabled="!noticeMore" @click="loadReminders(noticeOffset + 50)"
          >下一页</ElButton
        >
      </div>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, inject, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, newKey } from "../archive/intake";
import AssessmentItem from "./item.vue";
import AssessmentIssues from "./issues.vue";
import AssessmentRoundWorkflow from "./round-workflow.vue";
import AssessmentDossier from "./dossier.vue";
import NewRound from "./new-round.vue";
import RoundReport from "./round-report.vue";
import StandardMapping from "./standard-mapping.vue";
import AssessmentKnowledge from "./knowledge.vue";
import { portalLinks, type AssessmentTarget } from "../portal-links";
import { itemStates, roundStates, type RoundState } from "./review-ui";
import {
  materialLabels,
  type BusinessType,
  type Node,
  type Page,
  type Person,
  type Project,
  type Roles,
  type Standard,
} from "./types";

type Options = {
  can_import: boolean;
  can_create: boolean;
  departments: Person[];
  campuses: Person[];
};
type Notice = {
  id: number;
  project_id: number | null;
  round_id: number | null;
  node_id: number | null;
  title: string | null;
  reason: string;
  delivered_at: string;
  read_at: string | null;
};
const props = defineProps<{
  businessType: BusinessType;
  portalTarget?: AssessmentTarget;
  noticeTarget?: number;
}>();
const links = inject(portalLinks);
const portalTab =
  props.businessType === "LARGE_HOSPITAL_INSPECTION" ? "inspection" : "accreditation";
const base = `/assessments/${props.businessType}`;
const isInspection = props.businessType === "LARGE_HOSPITAL_INSPECTION";
const options = ref<Options>();
const projects = ref<Project[]>([]);
const projectMore = ref(false);
const standards = ref<Standard[]>([]);
const standardMore = ref(false);
const selectedStandard = ref<number>();
const standardDetail = ref<Standard>();
const standardsLoading = ref(false);
const diagnosticEntries = computed(
  () => standardDetail.value?.diagnostics?.sheets || standardDetail.value?.diagnostics?.tables || []
);
const importOpen = ref(false);
const standardOpen = ref(false);
const projectOpen = ref(false);
const assignmentOpen = ref(false);
const itemOpen = ref(false);
const roundReviewOpen = ref(false);
const newRoundOpen = ref(false);
const reportOpen = ref(false);
const dossierOpen = ref(false);
const mappingOpen = ref(false);
const knowledgeOpen = ref(false);
const issuesOpen = ref(false);
const remindersOpen = ref(false);
const standardFile = ref<File>();
const standardForm = reactive({ title: "", version: "", source_note: "" });
const projectForm = reactive({
  title: "",
  standard_id: undefined as number | undefined,
  owner_dept_id: undefined as number | undefined,
  campus_ids: [] as number[],
  cutoff: "",
  trial: true,
  classification: 1,
});
const roles = reactive<Partial<Roles>>({ collaborator_ids: [], submission_order: 1 });
const people = ref<Person[]>([]);
const peopleAfter = ref<number | null>(null);
const peopleKeyword = ref("");
let peopleRequest = 0;
const projectId = ref<number>();
const detail = ref<Project>();
const roundId = ref<number>();
const round = computed(() => detail.value?.rounds?.find((item) => item.id === roundId.value));
const roundPath = computed(() =>
  detail.value && roundId.value
    ? `${base}/projects/${detail.value.id}/rounds/${roundId.value}`
    : undefined
);
const nodeId = ref<number>();
const nodes = ref<Node[]>([]);
const path = ref<Node[]>([]);
const selected = reactive(new Map<number, Node>());
const keyword = ref("");
const appliedKeyword = ref("");
const filter = ref<"tree" | "assigned" | "gaps">("tree");
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const failed = ref(false);
const nodesLoading = ref(false);
const nodesFailed = ref(false);
const saving = ref(false);
let projectRequest = 0;
let nodeRequest = 0;
let pendingProject: { data: string; key: string } | undefined;
const reminders = ref<Notice[]>([]);
const unread = ref(false);
const noticeOffset = ref(0);
const noticeMore = ref(false);
let noticeRequest = 0;

watch(nodeId, (value) => {
  itemOpen.value = value !== undefined;
});
watch(itemOpen, (value) => {
  if (!value) nodeId.value = undefined;
});

async function initialize() {
  loading.value = true;
  failed.value = false;
  try {
    options.value = await api<Options>("/assessments/options");
    await loadProjects(0);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function loadProjects(start: number) {
  const result = await api<Page<Project>>(base + "/projects", { params: { offset: start } });
  projects.value = start ? [...projects.value, ...result.items] : result.items;
  projectMore.value = result.has_more;
}

async function openProject(id: number, preferredRound?: number) {
  if (!id) return;
  const request = ++projectRequest;
  nodeRequest++;
  loading.value = true;
  failed.value = false;
  detail.value = undefined;
  nodeId.value = undefined;
  selected.clear();
  try {
    const result = await api<Project>(`${base}/projects/${id}`);
    if (request !== projectRequest) return;
    if (preferredRound && !result.rounds?.some((entry) => entry.id === preferredRound)) {
      failed.value = true;
      return false;
    }
    detail.value = result;
    roundId.value = preferredRound ?? result.rounds?.[0]?.id;
    filter.value = "tree";
    keyword.value = "";
    appliedKeyword.value = "";
    await resetNodes();
    return request === projectRequest;
  } catch {
    if (request === projectRequest) failed.value = true;
  } finally {
    if (request === projectRequest) loading.value = false;
  }
}

async function loadNodes(start: number) {
  if (!roundPath.value) return;
  const request = ++nodeRequest;
  nodesLoading.value = true;
  nodesFailed.value = false;
  try {
    const result = await api<Page<Node>>(roundPath.value + "/nodes", {
      params: {
        parent: path.value.at(-1)?.key,
        keyword: appliedKeyword.value,
        assigned: filter.value === "assigned",
        gaps: filter.value === "gaps",
        offset: start,
      },
    });
    if (request !== nodeRequest) return;
    nodes.value = result.items;
    offset.value = start;
    more.value = result.has_more;
  } catch {
    if (request === nodeRequest) {
      nodes.value = [];
      nodesFailed.value = true;
    }
  } finally {
    if (request === nodeRequest) nodesLoading.value = false;
  }
}

function roundChanged(status: RoundState, revision: number) {
  if (!round.value) return;
  if (round.value.status !== status || round.value.revision !== revision) {
    round.value.status = status;
    round.value.revision = revision;
    refreshNode();
  }
}

function changeRound() {
  selected.clear();
  nodeId.value = undefined;
  return resetNodes();
}

async function roundCreated(id: number) {
  newRoundOpen.value = false;
  if (detail.value) await openProject(detail.value.id, id);
}

function resetNodes() {
  path.value = [];
  return loadNodes(0);
}
function search() {
  appliedKeyword.value = keyword.value.trim();
  void resetNodes();
}
function openBranch(node: Node) {
  path.value.push(node);
  keyword.value = "";
  appliedKeyword.value = "";
  void loadNodes(0);
}
function changeBranch(index: number) {
  path.value = path.value.slice(0, index + 1);
  void loadNodes(0);
}
function toggle(node: Node) {
  if (selected.has(node.id)) selected.delete(node.id);
  else if (selected.size < 50) selected.set(node.id, node);
  else ElMessage.warning("一次最多选择 50 条。");
}
function refreshNode() {
  selected.clear();
  void loadNodes(offset.value);
}

async function loadStandards(start: number) {
  standardsLoading.value = true;
  try {
    const result = await api<Page<Standard>>(base + "/standards", { params: { offset: start } });
    standards.value = start ? [...standards.value, ...result.items] : result.items;
    standardMore.value = result.has_more;
  } finally {
    standardsLoading.value = false;
  }
}
async function showStandards() {
  standardOpen.value = true;
  await loadStandards(0);
}
async function loadStandardDetail(id: number) {
  standardDetail.value = await api<Standard>(`${base}/standards/${id}`);
}
function setStandardFile(event: Event) {
  standardFile.value = (event.target as HTMLInputElement).files?.[0];
}
async function importStandard() {
  if (!standardFile.value || saving.value) return;
  saving.value = true;
  try {
    const form = new FormData();
    form.append("file", standardFile.value);
    Object.entries(standardForm).forEach(([key, value]) => form.append(key, value.trim()));
    standardDetail.value = await api<Standard>(base + "/standards", {
      method: "post",
      data: form,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120_000,
    });
    selectedStandard.value = standardDetail.value.id;
    importOpen.value = false;
    standardFile.value = undefined;
    await loadStandards(0);
  } finally {
    saving.value = false;
  }
}
async function reason(title: string, note: string, max = 250) {
  const value = await ElMessageBox.prompt(note, title, {
    inputType: "textarea",
    inputValidator: (text) =>
      (!!text?.trim() && text.trim().length <= max) || `请输入 1 至 ${max} 字`,
  }).catch(() => null);
  return value?.value.trim();
}
async function release() {
  const row = standardDetail.value;
  if (!row || saving.value) return;
  const note = await reason("确认标准", "填写正式适用依据、版本与范围", 500);
  if (!note) return;
  saving.value = true;
  try {
    standardDetail.value = await api<Standard>(`${base}/standards/${row.id}/release`, {
      method: "post",
      data: { reason: note },
    });
    await loadStandards(0);
  } finally {
    saving.value = false;
  }
}
async function showProjectForm() {
  projectOpen.value = true;
  await loadStandards(0);
  if (standards.value.length === 1) projectForm.standard_id = standards.value[0]?.id;
  if (options.value?.departments.length === 1)
    projectForm.owner_dept_id = options.value.departments[0]?.id;
}
async function createProject() {
  if (
    saving.value ||
    !projectForm.title.trim() ||
    !projectForm.standard_id ||
    !projectForm.owner_dept_id ||
    !projectForm.cutoff
  ) {
    ElMessage.warning("请填写项目名称、标准、科室和截止日期。");
    return;
  }
  const data = JSON.stringify(projectForm);
  if (pendingProject?.data !== data) pendingProject = { data, key: newKey() };
  saving.value = true;
  try {
    const project = await api<Project>(base + "/projects", {
      method: "post",
      data: projectForm,
      headers: { "Idempotency-Key": pendingProject.key },
    });
    projectOpen.value = false;
    pendingProject = undefined;
    await loadProjects(0);
    projectId.value = project.id;
    await openProject(project.id);
  } finally {
    saving.value = false;
  }
}
async function showAssignment() {
  assignmentOpen.value = true;
  await findPeople(0);
}
async function findPeople(after: number) {
  if (!detail.value) return;
  const request = ++peopleRequest;
  const result = await api<{ items: Person[]; after: number | null }>(
    `${base}/projects/${detail.value.id}/people`,
    { params: { after, keyword: peopleKeyword.value.trim() } }
  );
  if (request !== peopleRequest) return;
  const current = new Set([
    roles.primary_id,
    roles.reviewer_id,
    roles.substitute_id,
    ...(roles.collaborator_ids || []),
  ]);
  const retained = after ? people.value : people.value.filter((person) => current.has(person.id));
  people.value = [
    ...new Map([...retained, ...result.items].map((person) => [person.id, person])).values(),
  ];
  peopleAfter.value = result.after;
}
async function assign() {
  if (
    !roundPath.value ||
    saving.value ||
    !roles.primary_id ||
    !roles.reviewer_id ||
    !roles.due_on ||
    !selected.size
  ) {
    ElMessage.warning("请选定主责、审核人和办理时限。");
    return;
  }
  saving.value = true;
  try {
    await api(roundPath.value + "/assign", {
      method: "post",
      data: {
        items: [...selected.values()].map((row) => ({ node_id: row.id, revision: row.revision })),
        responsibilities: { ...roles, substitute_id: roles.substitute_id || undefined },
      },
    });
    assignmentOpen.value = false;
    refreshNode();
  } finally {
    saving.value = false;
  }
}
async function remind() {
  if (!roundPath.value || saving.value || !selected.size) return;
  const note = await reason("催办", "填写这批条目的催办说明");
  if (!note || !roundPath.value) return;
  saving.value = true;
  try {
    const result = await api<{ delivered: number }>(roundPath.value + "/remind", {
      method: "post",
      data: { node_ids: [...selected.keys()], reason: note },
      headers: { "Idempotency-Key": newKey() },
    });
    ElMessage.success(`已送达 ${result.delivered} 条站内催办`);
  } finally {
    saving.value = false;
  }
}
async function openReminders() {
  remindersOpen.value = true;
  await loadReminders(0);
}
async function loadReminders(start: number) {
  const request = ++noticeRequest;
  const result = await api<Page<Notice>>(base + "/reminders", {
    params: { offset: start, unread: unread.value },
  });
  if (request === noticeRequest) {
    reminders.value = result.items;
    noticeOffset.value = start;
    noticeMore.value = result.has_more;
  }
}
async function readNotice(notice: Notice) {
  const target = await api<Notice>(`${base}/reminders/${notice.id}/read`, { method: "post" });
  if (!target.project_id || !target.round_id || !target.node_id) {
    await loadReminders(noticeOffset.value);
    return;
  }
  remindersOpen.value = false;
  projectId.value = target.project_id;
  if (await openProject(target.project_id, target.round_id)) nodeId.value = target.node_id;
}

watch(
  () => props.portalTarget,
  async (target) => {
    if (!target || target.businessType !== props.businessType) return;
    projectId.value = target.projectId;
    if (await openProject(target.projectId, target.roundId)) nodeId.value = target.nodeId;
  },
  { immediate: true }
);
watch(
  () => props.noticeTarget,
  (target) => {
    if (target) void openReminders();
  },
  { immediate: true }
);
watch(
  () => links?.active.value,
  (active) => {
    if (active === portalTab) return;
    itemOpen.value = false;
    nodeId.value = undefined;
    dossierOpen.value = false;
    reportOpen.value = false;
    knowledgeOpen.value = false;
    remindersOpen.value = false;
  }
);
onMounted(() => void initialize());
</script>

<style scoped>
.assessment {
  display: grid;
  gap: 0.8rem;
  min-width: 0;
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
.toolbar :deep(.el-button) {
  margin-left: 0;
}
.project,
.keyword {
  width: min(100%, 18rem);
}
.project-meta {
  margin: 0;
}
.path {
  margin-bottom: 0.25rem;
}
.path :deep(.el-button) {
  max-width: 16rem;
  overflow: hidden;
  text-overflow: ellipsis;
}
.records {
  display: grid;
  gap: 0.5rem;
  list-style: none;
  padding: 0;
  margin: 0;
}
.records li {
  display: flex;
  align-items: start;
  gap: 0.45rem;
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.35rem 0;
  min-width: 0;
}
.records li > div {
  min-width: 0;
  overflow-wrap: anywhere;
}
.records p {
  margin: 0.2rem 0 0;
  color: var(--el-text-color-secondary);
}
.wrap {
  white-space: normal;
  height: auto;
  text-align: left;
  line-height: 1.45;
}
.wrap :deep(span) {
  white-space: normal;
  word-break: break-word;
}
</style>
