<template>
  <section class="archive-search">
    <ElForm label-position="top" @submit.prevent="submit">
      <div class="search-row">
        <ElFormItem label="关键词">
          <ElInput
            v-model="form.q"
            clearable
            maxlength="120"
            placeholder="标题、档号、正文关键词"
          />
        </ElFormItem>
        <ElFormItem label="检索范围">
          <ElSelect v-model="form.mode">
            <ElOption label="元数据与正文" value="all" />
            <ElOption label="仅元数据" value="metadata" />
            <ElOption label="仅正文" value="body" />
          </ElSelect>
        </ElFormItem>
        <ElButton type="primary" native-type="submit" :loading="loading">检索</ElButton>
      </div>
      <details class="filters">
        <summary>筛选条件</summary>
        <div class="filter-grid">
          <ElFormItem v-for="facet in facets" :key="facet.key" :label="facet.label">
            <ElSelect v-model="form[facet.key]" clearable filterable placeholder="全部">
              <ElOption
                v-for="choice in options[facet.options]"
                :key="choice.id"
                :value="choice.id"
                :label="choice.name"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="状态">
            <ElSelect v-model="form.state" clearable placeholder="全部">
              <ElOption label="已发布" value="published" />
              <ElOption label="已归档" value="frozen" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="密级">
            <ElSelect v-model="form.classification" clearable placeholder="全部">
              <ElOption label="普通" :value="0" />
              <ElOption label="内部" :value="1" />
              <ElOption label="高敏感" :value="2" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="在该日有效">
            <ElDatePicker v-model="form.active_on" type="date" value-format="YYYY-MM-DD" />
          </ElFormItem>
        </div>
        <p v-if="optionsFailed" role="alert">
          筛选选项加载失败。<ElButton link @click="loadOptions">重试</ElButton>
        </p>
      </details>
      <ElCheckbox v-model="includeHistory">包含历史版本</ElCheckbox>
    </ElForm>

    <p v-if="failed" role="alert">搜索失败，可重新检索。</p>
    <p v-else-if="searched && !loading && !items.length">没有符合条件的可查看档案。</p>
    <ul v-if="items.length" v-loading="loading" class="results">
      <li v-for="item in items" :key="item.id">
        <div class="result-title">
          <strong>{{ item.title }}</strong>
          <ElTag size="small" type="info">{{
            item.state === "frozen" ? "已归档" : "已发布"
          }}</ElTag>
        </div>
        <p>
          第 {{ item.version_no }} 版{{ item.is_current ? " · 当前正式版" : ""
          }}{{ item.document_number ? " · " + item.document_number : "" }}
        </p>
        <p v-if="item.hit" class="excerpt">{{ item.hit.snippet }}</p>
        <div class="actions">
          <span v-if="item.hit"
            >{{ item.hit.page_label }} · 校对修订 {{ item.hit.review_revision }}</span
          >
          <span v-else>{{ indexLabels[item.index.status] }}</span>
          <ElButton
            v-if="item.hit"
            link
            type="primary"
            :loading="opening === item.id"
            @click="openChunk(item)"
            >查看相关片段</ElButton
          >
          <template v-if="selectable">
            <ElButton
              link
              type="primary"
              @click="
                emit('select', {
                  version_id: item.id,
                  title: item.title,
                  version_no: item.version_no,
                })
              "
            >
              选择整版
            </ElButton>
          </template>
          <ElButton v-else link type="primary" @click="emit('open', item.id)"
            >打开档案版本</ElButton
          >
        </div>
      </li>
    </ul>
    <div v-if="searched" class="actions">
      <ElButton :disabled="!offset || loading" @click="page(offset - pageSize)">上一页</ElButton>
      <ElButton :disabled="!hasMore || loading" @click="page(offset + pageSize)">下一页</ElButton>
    </div>

    <ElDialog
      v-model="chunkOpen"
      append-to-body
      destroy-on-close
      title="档案正文片段"
      width="min(94vw, 740px)"
      @closed="selected = undefined"
    >
      <template v-if="selected">
        <h3>{{ selected.title }}</h3>
        <p>
          第 {{ selected.version_no }} 版 · {{ selected.page_label }} · 校对修订
          {{ selected.review_revision }}
        </p>
        <pre class="chunk-text">{{ selected.content }}</pre>
        <div class="actions">
          <ElButton v-if="selectable" type="primary" @click="selectChunk(selected)">
            选择此片段
          </ElButton>
          <ElButton v-else type="primary" @click="emit('open', selected.version_id)"
            >打开来源版本</ElButton
          >
        </div>
      </template>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { api } from "./intake";
import { indexLabels, type EvidenceSource, type IndexState } from "./search-types";

type Named = { id: number; name: string };
type Filters = {
  q: string;
  mode: "all" | "metadata" | "body";
  directory_id?: number;
  category_id?: number;
  campus_id?: number;
  department_id?: number;
  classification?: number;
  state?: "published" | "frozen";
  active_on?: string;
};
type Facets = Record<"directories" | "categories" | "campuses" | "departments", Named[]>;
type Choice = {
  key: "directory_id" | "category_id" | "campus_id" | "department_id";
  label: string;
  options: keyof Facets;
};
type Hit = { chunk_key: string; page_label: string; review_revision: number; snippet: string };
type Result = {
  id: number;
  title: string;
  version_no: number;
  state: "published" | "frozen";
  is_current: boolean;
  document_number?: string;
  index: IndexState;
  hit?: Hit | null;
};
type Chunk = Omit<Hit, "snippet"> & {
  title: string;
  version_id: number;
  version_no: number;
  content: string;
};

defineProps<{ selectable?: boolean }>();
const emit = defineEmits<{ open: [versionId: number]; select: [source: EvidenceSource] }>();

function selectChunk(chunk: Chunk) {
  const { version_id, version_no, title, chunk_key, page_label } = chunk;
  chunkOpen.value = false;
  emit("select", { version_id, version_no, title, chunk_key, page_label });
}
const pageSize = 25;
const form = reactive<Filters>({ q: "", mode: "all" });
const includeHistory = ref(false);
const options = ref<Facets>({ directories: [], categories: [], campuses: [], departments: [] });
const facets: Choice[] = [
  { key: "directory_id", label: "目录", options: "directories" },
  { key: "category_id", label: "分类", options: "categories" },
  { key: "department_id", label: "责任科室", options: "departments" },
  { key: "campus_id", label: "院区", options: "campuses" },
];
const optionsFailed = ref(false);
const items = ref<Result[]>([]);
const searched = ref(false);
const failed = ref(false);
const loading = ref(false);
const hasMore = ref(false);
const offset = ref(0);
const opening = ref<number>();
const chunkOpen = ref(false);
const selected = ref<Chunk>();
let applied = { ...form, current_only: true };
let disposed = false;

async function loadOptions() {
  optionsFailed.value = false;
  try {
    options.value = await api<Facets>("/archives/search/options");
  } catch {
    optionsFailed.value = true;
  }
}

async function page(start: number) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    const filters = Object.fromEntries(
      Object.entries(applied).filter(
        ([, value]) => value !== "" && value !== null && value !== undefined
      )
    );
    const result = await api<{ items: Result[]; has_more: boolean }>("/archives/search", {
      method: "post",
      data: { ...filters, offset: start },
    });
    items.value = result.items;
    hasMore.value = result.has_more;
    offset.value = start;
    searched.value = true;
  } catch {
    items.value = [];
    hasMore.value = false;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

function submit() {
  if (loading.value) return;
  applied = { ...form, q: form.q.trim(), current_only: !includeHistory.value };
  void page(0);
}

async function openChunk(item: Result) {
  if (!item.hit || opening.value !== undefined) return;
  opening.value = item.id;
  try {
    const result = await api<Chunk>("/archive-knowledge-chunks/" + item.hit.chunk_key);
    if (disposed) return;
    selected.value = result;
    chunkOpen.value = true;
  } catch {
    item.hit = null;
    // The request client displays the error; refresh removes results that are no longer available.
    await page(offset.value);
  } finally {
    opening.value = undefined;
  }
}

onMounted(() => void loadOptions());
onBeforeUnmount(() => {
  disposed = true;
});
</script>

<style scoped>
.archive-search,
.results {
  display: grid;
  gap: 0.75rem;
}
.search-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(9rem, 12rem) auto;
  align-items: end;
  gap: 0.5rem;
}
.search-row :deep(.el-form-item) {
  margin-bottom: 0;
}
.filter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr));
  gap: 0 0.7rem;
  margin-top: 0.75rem;
}
.filter-grid :deep(.el-date-editor) {
  max-width: 100%;
}
.filters {
  margin-top: 0.75rem;
}
.filters summary {
  cursor: pointer;
}
.results {
  list-style: none;
  padding: 0;
  margin: 0;
}
.results li {
  display: grid;
  gap: 0.35rem;
  border-bottom: 1px solid var(--el-border-color-light);
  padding-bottom: 0.65rem;
  overflow-wrap: anywhere;
}
.results p {
  margin: 0;
}
.excerpt,
.chunk-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.chunk-text {
  max-height: 50vh;
  overflow: auto;
  font: inherit;
}
.result-title,
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
@media (width < 550px) {
  .search-row {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .search-row :deep(.el-form-item:first-child) {
    grid-column: 1 / -1;
  }
}
</style>
