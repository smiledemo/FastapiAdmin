<template>
  <section v-loading="loading" class="knowledge">
    <ElRadioGroup
      v-if="result?.can_manage || result?.can_review"
      v-model="gallery"
      @change="load(0)"
    >
      <ElRadioButton :value="true">知识广场</ElRadioButton>
      <ElRadioButton :value="false">知识库与发布审核</ElRadioButton>
    </ElRadioGroup>
    <div v-if="gallery && result && projectTarget" class="controls">
      <ElButton :disabled="saving" @click="toggleSubscription">
        {{ result.subscription_id ? "取消订阅项目" : "订阅项目更新" }}
      </ElButton>
    </div>
    <p v-if="failed" role="alert">
      知识列表加载失败。<ElButton link @click="load(offset)">重试</ElButton>
    </p>
    <p v-else-if="result && !result.items.length">当前页没有可访问的知识。</p>
    <ul v-if="result?.items.length">
      <li v-for="entry in result.items" :key="entry.id">
        <strong>{{ entry.title }}</strong> · {{ statuses[entry.status] }} ·
        {{ entry.review_due }} 复核
        <p>
          {{ entry.sharing === "project" ? "项目范围" : "所属科室范围"
          }}<span v-if="entry.revises_id"> · 修订自 #{{ entry.revises_id }}</span>
        </p>
        <div class="controls">
          <ElButton
            v-if="projectTarget && links"
            link
            @click="
              links.assessment({ ...projectTarget, roundId: entry.round_id, nodeId: entry.node_id })
            "
          >
            打开原条目
          </ElButton>
          <ElButton link type="primary" @click="openSource(entry.source.version_id)">
            {{ entry.source.title }} · 第 {{ entry.source.version_no }} 版{{
              entry.source.location?.page_label ? " · " + entry.source.location.page_label : ""
            }}
          </ElButton>
          <ElButton v-if="gallery" :disabled="saving" @click="act(entry, 'feedback')"
            >反馈纠错</ElButton
          >
          <ElButton v-if="gallery" :disabled="saving" @click="toggleFavorite(entry)">
            {{ entry.favorite_id ? "取消收藏" : "收藏" }}
          </ElButton>
          <template v-else>
            <ElButton
              v-if="entry.can_review"
              :disabled="saving"
              type="primary"
              @click="act(entry, 'publish')"
              >审核发布</ElButton
            >
            <ElButton v-if="entry.can_review" :disabled="saving" @click="act(entry, 'return')"
              >退回</ElButton
            >
            <ElButton
              v-if="result.can_manage && entry.status !== 'superseded'"
              :disabled="saving"
              @click="revise = entry"
              >提交修订</ElButton
            >
          </template>
        </div>
        <details v-if="entry.feedback.length">
          <summary>纠错反馈（{{ entry.feedback.length }}）</summary>
          <p v-for="feedback in entry.feedback" :key="feedback.created_at">{{ feedback.reason }}</p>
        </details>
      </li>
    </ul>
    <div v-if="offset || result?.has_more">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!result?.has_more || loading" @click="load(offset + 50)"
        >下一页</ElButton
      >
    </div>
  </section>
  <ElDialog
    :model-value="!!revise"
    title="提交知识修订"
    append-to-body
    width="min(94vw, 620px)"
    destroy-on-close
    @close="revise = undefined"
  >
    <KnowledgeForm
      v-if="revise"
      :path="path"
      :seed="{
        roundId: revise.round_id,
        nodeId: revise.node_id,
        evidenceId: revise.evidence_id,
        revisesId: revise.id,
        sourceTitle: revise.source.title,
        title: revise.title,
        sharing: revise.sharing,
      }"
      @done="revisionDone"
    />
  </ElDialog>
  <ElDialog
    v-model="sourceOpen"
    title="知识来源档案"
    append-to-body
    width="min(94vw, 820px)"
    destroy-on-close
  >
    <ArchiveDelivery
      v-if="sourceOpen && source"
      :resource-id="source.resource_id"
      :can-preview="source.can_preview"
      :can-download="source.can_download"
    />
  </ElDialog>
</template>

<script setup lang="ts">
import { inject, onMounted, ref } from "vue";
import ArchiveDelivery from "../archive/delivery.vue";
import { api } from "../archive/intake";
import KnowledgeForm from "./knowledge-form.vue";
import { actionReason } from "./review-ui";
import {
  removeKnowledgePreference,
  subscribeKnowledge,
  toggleKnowledgeFavorite,
} from "./personal-knowledge";
import type { Page } from "./types";

import { portalLinks, type AssessmentTarget } from "../portal-links";

const props = defineProps<{ path: string; projectTarget?: AssessmentTarget }>();
const links = inject(portalLinks);
const statuses = {
  pending: "待审核",
  returned: "已退回",
  published: "已发布",
  superseded: "已有新版本",
  review_due: "待到期复核",
};
const actions = { feedback: "提交纠错反馈", publish: "审核发布", return: "退回知识" };
type Action = keyof typeof actions;
type Entry = {
  id: number;
  title: string;
  status: keyof typeof statuses;
  review_due: string;
  sharing: "project" | "department";
  source: {
    title: string;
    version_id: number;
    version_no: number;
    location?: { page_label?: string };
  };
  feedback: { reason: string; created_at: string }[];
  round_id: number;
  node_id: number;
  evidence_id: number;
  revises_id: number | null;
  can_review: boolean;
  favorite_id?: number | null;
};
type Delivery = { resource_id: number; can_preview: boolean; can_download: boolean };
const result = ref<
  Page<Entry> & { can_manage: boolean; can_review: boolean; subscription_id?: number | null }
>();
const gallery = ref(true);
const failed = ref(false);
const offset = ref(0);
const loading = ref(false);
const saving = ref(false);
const revise = ref<Entry>();
const source = ref<Delivery>();
const sourceOpen = ref(false);
async function load(start: number) {
  loading.value = true;
  failed.value = false;
  try {
    result.value = await api(props.path, { params: { offset: start, gallery: gallery.value } });
    offset.value = start;
  } catch {
    result.value = undefined;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function openSource(id: number) {
  if (links) {
    links.archive(id);
    return;
  }
  try {
    source.value = await api<Delivery>("/archive-versions/" + id);
    sourceOpen.value = true;
  } catch {
    source.value = undefined;
  }
}
async function act(entry: Entry, action: Action) {
  if (saving.value) return;
  const reason = await actionReason(actions[action], "请填写办理依据（最多 350 字）");
  if (!reason || reason.length > 350 || saving.value) return;
  saving.value = true;
  try {
    await api(`${props.path}/${entry.id}/actions`, { method: "post", data: { action, reason } });
  } catch {
    failed.value = true;
  } finally {
    await load(offset.value);
    saving.value = false;
  }
}
async function toggleFavorite(entry: Entry) {
  if (saving.value) return;
  saving.value = true;
  try {
    entry.favorite_id = await toggleKnowledgeFavorite(entry);
  } catch {
    await load(offset.value);
  } finally {
    saving.value = false;
  }
}
async function toggleSubscription() {
  const current = result.value;
  const projectId = props.projectTarget?.projectId;
  if (!current || !projectId || saving.value) return;
  saving.value = true;
  try {
    if (current.subscription_id) {
      await removeKnowledgePreference("subscriptions", current.subscription_id);
      current.subscription_id = null;
    } else current.subscription_id = (await subscribeKnowledge(projectId)).id;
  } catch {
    await load(offset.value);
  } finally {
    saving.value = false;
  }
}
function revisionDone() {
  revise.value = undefined;
  void load(0);
}
onMounted(() => void load(0));
</script>

<style scoped>
.knowledge {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
.knowledge p {
  margin: 0;
}
.knowledge ul {
  padding-left: 1.25rem;
  margin: 0;
}
.knowledge li {
  margin-bottom: 0.75rem;
}
.controls {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.controls :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
  margin: 0;
}
</style>
