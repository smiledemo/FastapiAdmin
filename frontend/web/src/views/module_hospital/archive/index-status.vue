<template>
  <section v-if="state || failed" class="index-status">
    <div class="actions">
      <strong>档案索引</strong>
      <span v-if="state"
        >{{ indexLabels[state.status]
        }}<template v-if="state.chunk_count"> · {{ state.chunk_count }} 个知识片段</template></span
      >
      <ElButton link :loading="loading" @click="load">刷新索引</ElButton>
      <ElButton
        v-if="state?.can_rebuild && state.status !== 'queued'"
        link
        type="primary"
        :loading="working"
        @click="rebuild"
        >重建正文索引</ElButton
      >
    </div>
    <p v-if="failed" role="alert">无法读取索引状态，可刷新重试。</p>
    <p v-if="state?.projection === 'retrying'">知识索引同步正在重试，已建成的正文索引仍可检索。</p>
    <p v-else-if="state?.projection === 'ready' && state.status === 'ready'">知识索引已同步。</p>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "./intake";
import { indexLabels, type IndexState } from "./search-types";

const props = defineProps<{ versionId: number }>();
const endpoint = `/archive-versions/${props.versionId}/index`;
const state = ref<IndexState>();
const failed = ref(false);
const loading = ref(false);
const working = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;

async function load() {
  if (loading.value || disposed) return;
  clearTimeout(timer);
  loading.value = true;
  failed.value = false;
  try {
    state.value = await api<IndexState>(endpoint);
    if (!disposed && state.value.status === "queued") timer = setTimeout(load, 2500);
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function rebuild() {
  if (working.value) return;
  working.value = true;
  try {
    await api(endpoint + "/rebuild", { method: "post" });
    ElMessage.success("已提交索引重建");
    await load();
  } catch {
    // The request client displays the error.
  } finally {
    working.value = false;
  }
}

onMounted(load);
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(timer);
});
</script>

<style scoped>
.index-status {
  margin-top: 0.875rem;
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
.index-status p {
  margin: 0.25rem 0 0;
  color: var(--el-text-color-secondary);
}
</style>
