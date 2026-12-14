<template>
  <section v-loading="loading" class="material">
    <ElForm label-position="top" @submit.prevent="run(0, true)">
      <ElRadioGroup v-model="mode" :disabled="loading" @change="reset">
        <ElRadioButton value="material">查已确认材料</ElRadioButton>
        <ElRadioButton value="question">问答与原文引用</ElRadioButton>
      </ElRadioGroup>
      <ElFormItem :label="mode === 'material' ? '关键词' : '问题'" class="query">
        <ElInput v-model="text" maxlength="120" />
      </ElFormItem>
      <ElDatePicker
        v-model="activeOn"
        type="date"
        placeholder="适用日期"
        value-format="YYYY-MM-DD"
      />
      <details v-if="options.departments.length || options.categories.length" class="filters">
        <summary>科室与档案分类</summary>
        <div class="filter-fields">
          <ElSelect v-model="department" aria-label="档案所属科室" placeholder="全部科室" clearable>
            <ElOption
              v-for="row in options.departments"
              :key="row.id"
              :value="row.id"
              :label="row.name"
            />
          </ElSelect>
          <ElSelect v-model="category" aria-label="档案分类" placeholder="全部分类" clearable>
            <ElOption
              v-for="row in options.categories"
              :key="row.id"
              :value="row.id"
              :label="row.name"
            />
          </ElSelect>
        </div>
      </details>
      <ElButton
        type="primary"
        native-type="submit"
        :disabled="loading || (mode === 'question' && !text.trim())"
      >
        {{ mode === "material" ? "检索" : "查找原文依据" }}
      </ElButton>
    </ElForm>
    <p v-if="failed" role="alert">查询失败，请重试。</p>
    <template v-if="lookup">
      <p v-if="!lookup.items.length">未找到可访问且符合条件的已确认材料。</p>
      <ul v-else>
        <li v-for="row in lookup.items" :key="row.id">
          <ElButton link type="primary" @click="emit('source', row.id)"
            >{{ row.title }} · 第 {{ row.version_no }} 版</ElButton
          >
          <p v-if="row.hit">{{ row.hit.page_label }} · {{ row.hit.snippet }}</p>
        </li>
      </ul>
      <div v-if="offset || lookup.has_more">
        <ElButton :disabled="!offset || loading" @click="run(offset - 25)">上一页</ElButton>
        <ElButton :disabled="!lookup.has_more || loading" @click="run(offset + 25)"
          >下一页</ElButton
        >
      </div>
    </template>
    <template v-if="answer">
      <p v-for="hint in answer.hints" :key="hint" role="status">{{ hint }}</p>
      <ul v-if="answer.citations.length">
        <li v-for="citation in answer.citations" :key="citation.chunk_key">
          <ElButton link type="primary" @click="emit('source', citation.version_id)">
            {{ citation.title }} · 第 {{ citation.version_no }} 版 · {{ citation.page_label }}
          </ElButton>
          <blockquote>{{ citation.quote }}</blockquote>
        </li>
      </ul>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import type { Page } from "./types";

type Match = {
  id: number;
  title: string;
  version_no: number;
  hit: { page_label: string; snippet: string } | null;
};
type Citation = {
  chunk_key: string;
  version_id: number;
  version_no: number;
  title: string;
  page_label: string;
  quote: string;
};
type ArchiveOption = { id: number; name: string };
const props = defineProps<{ path: string }>();
const emit = defineEmits<{ source: [number] }>();
const mode = ref<"material" | "question">("material");
const text = ref("");
const activeOn = ref("");
const department = ref<number>();
const category = ref<number>();
const options = ref<{ departments: ArchiveOption[]; categories: ArchiveOption[] }>({
  departments: [],
  categories: [],
});
const lookup = ref<Page<Match>>();
const answer = ref<{ hints: string[]; citations: Citation[] }>();
const loading = ref(false);
const failed = ref(false);
const offset = ref(0);
let lastFilters: { q: string; active_on?: string; department_id?: number; category_id?: number } = {
  q: "",
};
function reset() {
  lookup.value = undefined;
  answer.value = undefined;
  failed.value = false;
  offset.value = 0;
}
async function run(start: number, useForm = false) {
  if (loading.value) return;
  reset();
  loading.value = true;
  try {
    if (mode.value === "question") {
      answer.value = await api(props.path + "/material-question", {
        method: "post",
        data: {
          question: text.value.trim(),
          active_on: activeOn.value || undefined,
          department_id: department.value || undefined,
          category_id: category.value || undefined,
        },
      });
    } else {
      if (useForm) {
        lastFilters = {
          q: text.value.trim(),
          active_on: activeOn.value || undefined,
          department_id: department.value || undefined,
          category_id: category.value || undefined,
        };
      }
      lookup.value = await api(props.path + "/material-search", {
        method: "post",
        data: { ...lastFilters, offset: start },
      });
      offset.value = start;
    }
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function loadOptions() {
  try {
    options.value = await api("/archives/search/options");
  } catch {
    // Keyword and date search remain available.
  }
}
onMounted(() => {
  void loadOptions();
  void run(0);
});
</script>

<style scoped>
.material {
  display: grid;
  gap: 0.75rem;
  overflow-wrap: anywhere;
}
.material p,
.material ul,
blockquote {
  margin: 0;
}
.material ul {
  padding-left: 1.25rem;
}
.material li {
  margin-bottom: 0.75rem;
}
.query {
  margin-top: 0.5rem;
}
.filters {
  margin: 0.5rem 0;
}
.filter-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.5rem;
}
.filter-fields :deep(.el-select) {
  width: min(100%, 16rem);
}
blockquote {
  border-left: 2px solid var(--el-border-color);
  padding-left: 0.75rem;
  white-space: pre-wrap;
}
.material li :deep(.el-button) {
  white-space: normal;
  height: auto;
  text-align: left;
}
</style>
