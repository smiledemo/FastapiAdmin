<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <ElFormItem label="记录类型">
      <ElSelect v-model="form.kind">
        <ElOption
          v-for="(label, value) in recordKinds"
          :key="value"
          :value="value"
          :label="label"
        />
      </ElSelect>
    </ElFormItem>
    <ElFormItem label="地点或问题位置"
      ><ElInput v-model="form.location" maxlength="200"
    /></ElFormItem>
    <ElFormItem label="现场说明"
      ><ElInput v-model="form.content" maxlength="4000" type="textarea" :rows="4"
    /></ElFormItem>

    <div v-if="detail.project && !rounds.length">
      <ElButton :loading="roundsLoading" @click="loadRounds">关联巡查或评审条目</ElButton>
    </div>
    <div v-if="rounds.length" class="fields">
      <ElFormItem label="关联轮次">
        <ElSelect v-model="roundId" clearable @change="resetRound">
          <ElOption
            v-for="row in rounds"
            :key="row.id"
            :value="row.id"
            :label="'第 ' + row.number + ' 轮 · ' + row.cutoff"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem v-if="roundId" label="检查要点或条款">
        <ElSelect
          v-model="nodeId"
          filterable
          remote
          clearable
          placeholder="输入编号或名称"
          :remote-method="searchNodes"
          :loading="nodesLoading"
          @change="loadIssues(0)"
        >
          <ElOption
            v-for="node in nodes"
            :key="node.id"
            :value="node.id"
            :label="node.code + ' ' + node.title"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem v-if="nodeId" label="关联整改问题">
        <ElSelect v-model="issueId" clearable filterable :loading="issuesLoading">
          <ElOption
            v-for="issue in issues"
            :key="issue.id"
            :value="issue.id"
            :label="'#' + issue.id + ' · ' + issue.title"
          />
        </ElSelect>
        <ElButton
          v-if="moreIssues"
          link
          :disabled="issuesLoading"
          @click="loadIssues(issues.length)"
          >更多问题</ElButton
        >
      </ElFormItem>
    </div>
    <ElFormItem :label="form.kind === 'photo' ? '照片档案' : '附件（选填）'">
      <ElButton @click="picker = true">{{ source ? "更换档案" : "选择档案" }}</ElButton>
      <ElButton v-if="source" link @click="source = undefined">清除</ElButton>
      <p v-if="source">
        {{ source.title }} · 第 {{ source.version_no }} 版 {{ source.page_label }}
      </p>
    </ElFormItem>
    <ElFormItem v-if="source" label="附件说明"
      ><ElInput v-model="reason" maxlength="250"
    /></ElFormItem>
    <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!ready"
      >保存现场记录</ElButton
    >
  </ElForm>
  <EvidencePicker v-model="picker" @select="(value) => (source = value)" />
</template>

<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import EvidencePicker from "../archive/evidence-picker.vue";
import { api, newKey } from "../archive/intake";
import type { EvidenceSource } from "../archive/search-types";
import type { Node, Page, Project, Round } from "../assessment/types";
import { recordKinds, type Detail, type RecordKind } from "./types";

const props = defineProps<{ detail: Detail }>();
const emit = defineEmits<{ saved: [] }>();
const form = reactive({
  kind: "observation" as RecordKind,
  content: "",
  location: props.detail.location,
});
const path = computed(
  () =>
    props.detail.project &&
    `/assessments/${props.detail.project.business_type}/projects/${props.detail.project.id}`
);
const rounds = ref<Round[]>([]);
const roundsLoading = ref(false);
const roundId = ref<number>();
const roundPath = computed(
  () => path.value && roundId.value && `${path.value}/rounds/${roundId.value}`
);
const nodes = ref<Node[]>([]);
const nodesLoading = ref(false);
const nodeId = ref<number>();
const issues = ref<{ id: number; title: string }[]>([]);
const issuesLoading = ref(false);
const moreIssues = ref(false);
const issueId = ref<number>();
const source = ref<EvidenceSource>();
const picker = ref(false);
const reason = ref("");
const saving = ref(false);
const ready = computed(
  () =>
    form.location.trim() &&
    form.content.trim() &&
    (!roundId.value || nodeId.value) &&
    (form.kind !== "photo" || source.value) &&
    (!source.value || reason.value.trim())
);
let nodeRequest = 0;
let issueRequest = 0;
let previous = "";
let key = newKey();
async function loadRounds() {
  if (!path.value || roundsLoading.value) return;
  roundsLoading.value = true;
  try {
    rounds.value = (await api<Project>(path.value)).rounds || [];
  } catch {
    rounds.value = [];
  } finally {
    roundsLoading.value = false;
  }
}
function resetRound() {
  ++nodeRequest;
  ++issueRequest;
  nodes.value = [];
  issues.value = [];
  nodeId.value = undefined;
  issueId.value = undefined;
  nodesLoading.value = false;
  issuesLoading.value = false;
  moreIssues.value = false;
}
async function searchNodes(value: string) {
  const request = ++nodeRequest;
  const keyword = value.trim().slice(0, 100);
  if (!roundPath.value || !keyword) {
    nodes.value = nodes.value.filter((row) => row.id === nodeId.value);
    nodesLoading.value = false;
    return;
  }
  nodesLoading.value = true;
  try {
    const result = await api<Page<Node>>(roundPath.value + "/nodes", { params: { keyword } });
    if (request !== nodeRequest) return;
    const current = nodes.value.filter((row) => row.id === nodeId.value);
    nodes.value = [
      ...new Map(
        [...current, ...result.items.filter((row) => row.actionable)].map((row) => [row.id, row])
      ).values(),
    ];
  } catch {
    // The request client reports search failures.
  } finally {
    if (request === nodeRequest) nodesLoading.value = false;
  }
}
async function loadIssues(offset: number) {
  const request = ++issueRequest;
  if (!offset) {
    issues.value = [];
    issueId.value = undefined;
    moreIssues.value = false;
  }
  if (!roundPath.value || !nodeId.value) {
    issuesLoading.value = false;
    return;
  }
  issuesLoading.value = true;
  try {
    const result = await api<Page<{ id: number; title: string }>>(roundPath.value + "/issues", {
      params: { node_id: nodeId.value, status: "all", offset },
    });
    if (request !== issueRequest) return;
    issues.value = [...issues.value, ...result.items];
    moreIssues.value = result.has_more;
  } catch {
    // Unlinked field records remain available.
  } finally {
    if (request === issueRequest) issuesLoading.value = false;
  }
}
async function save() {
  if (saving.value || !ready.value) return;
  const data = {
    ...form,
    round_id: roundId.value || null,
    node_id: nodeId.value || null,
    issue_id: issueId.value || null,
    attachment: source.value
      ? {
          source_version_id: source.value.version_id,
          chunk_key: source.value.chunk_key,
          reason: reason.value,
        }
      : null,
  };
  const fingerprint = JSON.stringify(data);
  if (previous && previous !== fingerprint) key = newKey();
  previous = fingerprint;
  saving.value = true;
  try {
    await api(`/meetings/${props.detail.id}/records`, {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    emit("saved");
  } catch {
    // Retain the record and request key for retry.
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
  gap: 0.5rem;
  margin-top: 0.65rem;
}
p {
  width: 100%;
  margin: 0.4rem 0 0;
  overflow-wrap: anywhere;
}
</style>
