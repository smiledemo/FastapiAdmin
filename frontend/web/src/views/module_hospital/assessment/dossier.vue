<template>
  <section v-loading="loading" class="dossier">
    <p v-if="failed" role="alert">应评材料加载失败。<ElButton link @click="load">重试</ElButton></p>
    <template v-if="dossier">
      <h3>{{ dossier.template }}</h3>
      <div class="controls">
        <ElTag>{{ statusLabels[dossier.status] }}</ElTag>
        <ElButton
          v-for="action in dossier.actions.filter((entry) => entry !== 'supplement')"
          :key="action"
          :disabled="saving"
          @click="act(action)"
          >{{ actions[action] }}</ElButton
        >
      </div>
      <ElFormItem v-if="dossier.versions.length" label="冻结材料版本">
        <ElSelect v-model="versionId" placeholder="请选择冻结版本">
          <ElOption
            v-for="entry in dossier.versions"
            :key="entry.id"
            :value="entry.id"
            :label="'修订 ' + entry.revision + ' · ' + actions[entry.action]"
          />
        </ElSelect>
      </ElFormItem>
      <h4 v-if="versionId && dossier.materials">{{ dossier.materials }}</h4>
      <RoundReport
        v-if="versionId"
        :path="path"
        :rounds="[round]"
        :current-id="round.id"
        fixed
        @select="openEntry"
      />
      <h4>{{ dossier.fieldwork || "现场与归档记录" }}</h4>
      <p v-if="!dossier.history.length">暂无办理记录。</p>
      <ul v-else class="history">
        <li v-for="entry in dossier.history" :key="entry.id">
          {{ actions[entry.action] }} · {{ new Date(entry.created_at).toLocaleString() }} · #{{
            entry.actor_id
          }}
          <p>{{ entry.reason }}</p>
        </li>
      </ul>
    </template>
  </section>
  <ElDialog
    v-model="entryOpen"
    title="冻结材料条目"
    append-to-body
    width="min(94vw, 680px)"
    destroy-on-close
  >
    <template v-if="entryOpen && node && versionId">
      <AssessmentSnapshot
        :path="`${roundPath}/dossier/${versionId}/nodes/${node.id}`"
        :title="node.title"
        dossier
      />
      <ElButton
        v-if="dossier?.actions.includes('supplement')"
        class="supplement"
        @click="pickerOpen = true"
        >选取补充举证</ElButton
      >
    </template>
  </ElDialog>
  <EvidencePicker v-model="pickerOpen" @select="supplement" />
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import EvidencePicker from "../archive/evidence-picker.vue";
import { api } from "../archive/intake";
import type { EvidenceSource } from "../archive/search-types";
import { actionReason, type ReviewEvent } from "./review-ui";
import RoundReport from "./round-report.vue";
import AssessmentSnapshot from "./snapshot.vue";
import type { Round } from "./types";

const props = defineProps<{ path: string; round: Round }>();
const roundPath = computed(() => props.path + "/rounds/" + props.round.id);
const actions = {
  freeze: "冻结材料",
  correct: "新增冻结更正",
  record: "记录现场情况",
  supplement: "补充举证",
  confirm: "确认反馈",
  archive: "归档结果",
};
type Action = keyof typeof actions;
const statusLabels = {
  preparation: "待冻结",
  frozen: "材料已冻结",
  fieldwork: "现场办理中",
  confirmed: "反馈已确认",
  archived: "结果已归档",
};
type Dossier = {
  status: keyof typeof statusLabels;
  revision: number;
  template: string;
  materials?: string;
  fieldwork?: string;
  actions: Action[];
  history: (ReviewEvent & { action: Action })[];
  versions: (ReviewEvent & { action: Action })[];
};
const dossier = ref<Dossier>();
const node = ref<{ id: number; title: string }>();
const versionId = ref<number>();
const entryOpen = ref(false);
const pickerOpen = ref(false);
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Dossier>(roundPath.value + "/dossier");
    dossier.value = result;
    versionId.value ??= result.versions[0]?.id;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
function openEntry(id: number, title: string) {
  node.value = { id, title };
  entryOpen.value = true;
}
async function supplement(source: EvidenceSource) {
  if (!node.value) return;
  await act("supplement", {
    node_id: node.value.id,
    source_version_id: source.version_id,
    chunk_key: source.chunk_key,
  });
}
async function act(action: Action, extra?: object) {
  if (saving.value || !dossier.value) return;
  const revision = dossier.value.revision;
  const reason = await actionReason(actions[action]);
  if (!reason || saving.value) return;
  saving.value = true;
  try {
    const result = await api<ReviewEvent>(roundPath.value + "/dossier", {
      method: "post",
      data: { action, revision, reason, ...extra },
    });
    if (action === "freeze" || action === "correct") versionId.value = result.id;
    entryOpen.value = false;
  } catch {
    // Reload the current revision after a conflict.
  } finally {
    await load();
    saving.value = false;
  }
}
onMounted(() => void load());
</script>

<style scoped>
.dossier {
  display: grid;
  gap: 0.75rem;
}
.dossier h3,
.dossier h4,
.dossier p {
  margin: 0;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.controls :deep(.el-button) {
  margin: 0;
}
.history {
  margin: 0;
  padding-left: 1.25rem;
  overflow-wrap: anywhere;
}
.history li {
  margin-bottom: 0.5rem;
}
.supplement {
  margin-top: 0.75rem;
}
</style>
