<template>
  <section v-loading="loading" class="snapshot">
    <h3>{{ title }}</h3>
    <p v-if="failed" role="alert">定稿条目加载失败。<ElButton link @click="load">重试</ElButton></p>
    <template v-if="item">
      <p>{{ item.conclusion }} · {{ item.conclusion_note }}</p>
      <h4>固定档案证据</h4>
      <p v-if="!evidence.length">没有已确认的档案证据。</p>
      <ul v-else>
        <li v-for="entry in evidence" :key="entry.id">
          <template v-if="entry.source">
            <ElButton link type="primary" @click="openSource(entry.source.version_id)">
              {{ entry.source.title }} · 第 {{ entry.source.version_no }} 版
            </ElButton>
            {{ entry.source.location?.page_label }}
          </template>
          <span v-else>来源当前不可访问</span>
        </li>
      </ul>
      <h4>固定指标版本</h4>
      <p v-if="!item.metrics.length">没有指标值。</p>
      <ul v-else>
        <li v-for="entry in item.metrics" :key="entry.id">
          {{ entry.code }} · 第 {{ entry.version }} 版 · {{ entry.value ?? "来源当前不可访问" }}
          <span v-if="entry.run_source">
            · {{ entry.unit }} · {{ entry.definition }} · 截止 {{ entry.cutoff }} · 运行 #{{
              entry.run_source.run_id
            }}
            · 快照 #{{ entry.run_source.snapshot_id }}
            <ElButton
              v-if="links && entry.run_source.definition_id"
              link
              @click="links.metric(entry.run_source)"
              >查看正式运行</ElButton
            >
          </span>
          <span v-else-if="entry.source">
            · {{ entry.unit }} · {{ entry.definition }} · {{ entry.cutoff }}</span
          >
        </li>
      </ul>
    </template>
    <ElDialog
      v-model="sourceOpen"
      title="档案调阅"
      append-to-body
      width="min(94vw, 850px)"
      destroy-on-close
    >
      <ArchiveDelivery
        v-if="sourceOpen && source"
        :resource-id="source.resource_id"
        :can-preview="source.can_preview"
        :can-download="source.can_download"
      />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref } from "vue";
import ArchiveDelivery from "../archive/delivery.vue";
import { api } from "../archive/intake";

import { portalLinks, type RunSource } from "../portal-links";

type Source = {
  version_id: number;
  version_no: number;
  title: string;
  location?: { page_label?: string };
};
type Evidence = { id: number; source: Source | null };
type Snapshot = {
  conclusion: string;
  conclusion_note: string;
  evidence: Evidence[];
  metrics: (Evidence & {
    code: string;
    version: number;
    value: string | null;
    unit: string;
    definition: string;
    cutoff: string;
    run_source?: RunSource | null;
  })[];
};
type Delivery = { resource_id: number; can_preview: boolean; can_download: boolean };
const props = defineProps<{ path: string; title: string; dossier?: boolean }>();
const links = inject(portalLinks);
const item = ref<Snapshot>();
const supplements = ref<Evidence[]>([]);
const evidence = computed(() => [...(item.value?.evidence || []), ...supplements.value]);
const loading = ref(false);
const failed = ref(false);
const source = ref<Delivery>();
const sourceOpen = ref(false);
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    if (props.dossier) {
      const result = await api<{ item: Snapshot; supplements: Evidence[] }>(props.path);
      item.value = result.item;
      supplements.value = result.supplements;
    } else {
      item.value = await api<Snapshot>(props.path);
    }
  } catch {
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
onMounted(() => void load());
</script>

<style scoped>
.snapshot {
  display: grid;
  gap: 0.65rem;
  overflow-wrap: anywhere;
}
.snapshot h3,
.snapshot h4,
.snapshot p,
.snapshot ul {
  margin: 0;
}
.snapshot ul {
  padding-left: 1.25rem;
}
.snapshot :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
}
</style>
