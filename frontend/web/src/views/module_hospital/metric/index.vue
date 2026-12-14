<template>
  <section class="registry" v-loading="loading">
    <div class="toolbar">
      <ElInput
        v-model.trim="keyword"
        maxlength="150"
        placeholder="搜索指标编码或名称"
        clearable
        @keyup.enter="load(0)"
        @clear="load(0)"
      />
      <ElButton @click="load(0)">查询</ElButton>
      <ElCheckbox v-model="pending" @change="load(0)">仅待复核或发布</ElCheckbox>
      <ElButton v-if="options?.can_create" type="primary" @click="createOpen = true"
        >新建指标</ElButton
      >
    </div>
    <p v-if="failed" role="alert">
      指标字典加载失败。<ElButton link @click="load(offset)">重试</ElButton>
    </p>
    <p v-else-if="!rows.length && !loading">暂无可查看的指标。</p>
    <ul v-else class="metrics">
      <li v-for="row in rows" :key="row.id">
        <ElButton link type="primary" @click="open(row.id)">{{ row.name }}</ElButton>
        <p>{{ row.code }} · {{ row.department }} · {{ row.responsible }}</p>
        <div class="toolbar">
          <ElTag v-if="row.active" type="success">第 {{ row.active.number }} 版生效</ElTag>
          <ElTag v-if="row.working" type="info"
            >第 {{ row.working.number }} 版{{ statusLabels[row.working.status] }}</ElTag
          >
        </div>
      </li>
    </ul>
    <div v-if="offset || more" class="toolbar">
      <ElButton :disabled="!offset || loading" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!more || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
    <ElDialog v-model="createOpen" title="新建指标" width="min(94vw, 820px)" destroy-on-close>
      <MetricEditor v-if="createOpen && options" :options="options" @saved="created" />
    </ElDialog>
    <ElDialog v-model="detailOpen" title="指标口径" width="min(94vw, 870px)" destroy-on-close>
      <MetricDetail
        v-if="detailOpen && selected"
        :key="selected"
        :definition-id="selected"
        @changed="load(offset)"
      />
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import MetricEditor from "./editor.vue";
import MetricDetail from "./detail.vue";
import { statusLabels, type Definition, type Options, type Page } from "./types";

const options = ref<Options>();
const rows = ref<Definition[]>([]);
const keyword = ref("");
const pending = ref(false);
const loading = ref(false);
const failed = ref(false);
const offset = ref(0);
const more = ref(false);
const createOpen = ref(false);
const detailOpen = ref(false);
const selected = ref<number>();
let sequence = 0;

async function load(start: number) {
  const current = ++sequence;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Definition>>("/metrics", {
      params: { offset: start, keyword: keyword.value, pending: pending.value },
    });
    if (current !== sequence) return;
    rows.value = result.items;
    more.value = result.has_more;
    offset.value = start;
  } catch {
    if (current === sequence) failed.value = true;
  } finally {
    if (current === sequence) loading.value = false;
  }
}

function open(id: number) {
  selected.value = id;
  detailOpen.value = true;
}

function created(id: number) {
  createOpen.value = false;
  void load(0);
  open(id);
}

onMounted(async () => {
  await Promise.all([
    load(0),
    api<Options>("/metrics/options")
      .then((value) => {
        options.value = value;
      })
      .catch(() => {}),
  ]);
});
</script>

<style scoped>
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.toolbar :deep(.el-button) {
  margin: 0;
}
.toolbar :deep(.el-input) {
  width: min(100%, 18rem);
}
.metrics {
  list-style: none;
  padding: 0;
  margin: 0.5rem 0;
}
.metrics li {
  padding: 0.7rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.metrics li :deep(.el-button) {
  height: auto;
  white-space: normal;
  text-align: left;
}
.metrics p {
  margin: 0.4rem 0;
}
</style>
