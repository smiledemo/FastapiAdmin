<template>
  <section class="personal-knowledge">
    <ElRadioGroup v-model="tab" aria-label="个人知识分类" @change="changeTab">
      <ElRadioButton value="search">检索</ElRadioButton>
      <ElRadioButton value="favorites">收藏</ElRadioButton>
      <ElRadioButton value="subscriptions">订阅</ElRadioButton>
      <ElRadioButton value="searches">常用检索</ElRadioButton>
    </ElRadioGroup>

    <ElForm v-if="tab === 'search'" label-position="top" @submit.prevent="runSearch">
      <div class="fields">
        <ElFormItem label="知识标题或来源档案名称">
          <ElInput v-model="filters.q" clearable maxlength="120" />
        </ElFormItem>
        <ElFormItem label="业务类型">
          <ElSelect v-model="businessTypeFilter" @change="filters.project_id = null">
            <ElOption label="全部" value="" />
            <ElOption
              v-for="(label, value) in businessLabels"
              :key="value"
              :label="label"
              :value="value"
            />
          </ElSelect>
        </ElFormItem>
      </div>
      <div class="controls">
        <ElButton v-if="project && filters.project_id !== project.id" @click="restrictToProject"
          >仅检索{{ project.title }}</ElButton
        >
        <ElButton v-if="filters.project_id" @click="filters.project_id = null">
          取消项目限定
        </ElButton>
        <span v-if="filters.project_id" class="hint">
          范围 {{ filters.project_id === project?.id ? project.title : "已保存的项目" }}
        </span>
      </div>
      <div class="controls">
        <ElButton native-type="submit" :loading="loading" type="primary">检索</ElButton>
        <ElButton :disabled="saving" @click="saveSearch">保存为常用检索</ElButton>
      </div>
    </ElForm>

    <div v-if="tab === 'subscriptions'" class="controls">
      <ElRadioGroup v-model="subscribeView" @change="load(0)">
        <ElRadioButton value="updates">发布更新</ElRadioButton>
        <ElRadioButton value="subscriptions">订阅项目</ElRadioButton>
      </ElRadioGroup>
      <ElButton v-if="project" :disabled="saving" @click="addSubscription"
        >订阅{{ project.title }}</ElButton
      >
      <ElButton :disabled="loading" @click="load(offset)">刷新</ElButton>
    </div>
    <div v-if="tab === 'favorites' || tab === 'searches'" class="controls">
      <ElButton :disabled="loading" @click="load(offset)">刷新</ElButton>
    </div>

    <div v-loading="loading">
      <p v-if="failed" role="alert">
        个人知识加载失败。<ElButton link @click="load(offset)">重试</ElButton>
      </p>
      <ElEmpty v-else-if="!items.length && !loading" :description="emptyText" />
      <article v-for="item in items" :key="item.id" class="entry">
        <template v-if="isPublication(item)">
          <strong>{{ item.title }}</strong>
          <p>{{ item.project_title }} · {{ item.review_due }} 复核</p>
          <div class="controls">
            <ElButton
              v-if="links"
              link
              type="primary"
              @click="links.archive(item.source.version_id)"
            >
              {{ item.source.title }} · 第 {{ item.source.version_no }} 版
            </ElButton>
            <ElButton v-if="links" link @click="openItem(item)">打开原条目</ElButton>
            <ElButton :disabled="saving" @click="favorite(item)">{{
              item.favorite_id ? "取消收藏" : "收藏"
            }}</ElButton>
          </div>
        </template>
        <template v-else-if="'entry' in item">
          <strong>{{ item.entry?.title || "该收藏当前不可访问" }}</strong>
          <p v-if="item.entry">{{ item.entry.project_title }}</p>
          <div class="controls">
            <ElButton
              v-if="links && item.entry"
              link
              type="primary"
              @click="links.archive(item.entry.source.version_id)"
              >{{ item.entry.source.title }} · 第 {{ item.entry.source.version_no }} 版</ElButton
            >
            <ElButton v-if="links && item.entry" link @click="openItem(item.entry)"
              >打开原条目</ElButton
            >
            <ElButton :disabled="saving" @click="remove('favorites', item.id)">取消收藏</ElButton>
          </div>
        </template>
        <template v-else-if="'project' in item">
          <strong>{{ item.project?.title || "该订阅项目当前不可访问" }}</strong>
          <p v-if="item.project">{{ businessLabels[item.project.business_type] }}</p>
          <div class="controls">
            <ElButton
              v-if="links && item.project"
              link
              type="primary"
              @click="
                links.assessment({
                  businessType: item.project.business_type,
                  projectId: item.project.id,
                })
              "
              >打开项目</ElButton
            >
            <ElButton :disabled="saving" @click="remove('subscriptions', item.id)"
              >取消订阅</ElButton
            >
          </div>
        </template>
        <template v-else>
          <strong>{{ item.name }}</strong>
          <p>
            {{ item.filters.q || "全部关键词"
            }}<span v-if="item.filters.project_id"> · 限定项目</span>
          </p>
          <div class="controls">
            <ElButton type="primary" plain @click="executeSaved(item)">执行检索</ElButton>
            <ElButton :disabled="saving" @click="remove('searches', item.id)">删除</ElButton>
          </div>
        </template>
      </article>
    </div>
    <div v-if="offset || more" class="controls">
      <ElButton :disabled="!offset || loading" @click="load(offset - pageSize)">上一页</ElButton>
      <ElButton :disabled="!more || loading" @click="load(offset + pageSize)">下一页</ElButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../archive/intake";
import { portalLinks } from "../portal-links";
import {
  personalKnowledgePath,
  removeKnowledgePreference,
  subscribeKnowledge,
  toggleKnowledgeFavorite,
  type Favorite,
  type KnowledgeFilters,
  type KnowledgeProject,
  type KnowledgePublication,
  type SavedSearch,
  type Subscription,
} from "./personal-knowledge";
import { actionReason } from "./review-ui";
import type { Page } from "./types";

const props = defineProps<{ project?: KnowledgeProject; active: boolean }>();
const links = inject(portalLinks);
const pageSize = 50;
const businessLabels = {
  LARGE_HOSPITAL_INSPECTION: "大型医院巡查",
  TERTIARY_HOSPITAL_ACCREDITATION: "三级医院等级评审",
};
type Tab = "search" | "favorites" | "subscriptions" | "searches";
type Item = KnowledgePublication | Favorite | Subscription | SavedSearch;
const tab = ref<Tab>("search");
const subscribeView = ref<"updates" | "subscriptions">("updates");
const filters = reactive<KnowledgeFilters>({ q: "", business_type: null, project_id: null });
const businessTypeFilter = computed({
  get: () => filters.business_type || "",
  set: (value: KnowledgeFilters["business_type"] | "") => {
    filters.business_type = value || null;
  },
});
const applied = ref<KnowledgeFilters>({ ...filters });
const items = ref<Item[]>([]);
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const saving = ref(false);
const failed = ref(false);
let sequence = 0;
const emptyText = computed(
  () =>
    ({
      search: "没有符合条件的可查看知识",
      favorites: "暂无收藏，可在知识广场或检索结果中添加",
      subscriptions:
        subscribeView.value === "updates" ? "订阅后发布的可访问更新会显示在这里" : "暂无订阅项目",
      searches: "暂无常用检索",
    })[tab.value]
);

function isPublication(item: Item): item is KnowledgePublication {
  return "source" in item;
}
function openItem(item: KnowledgePublication) {
  links?.assessment({
    businessType: item.business_type,
    projectId: item.project_id,
    roundId: item.round_id,
    nodeId: item.node_id,
  });
}
function restrictToProject() {
  if (props.project) {
    filters.project_id = props.project.id;
    filters.business_type = props.project.business_type;
  }
}
async function load(start: number) {
  const request = ++sequence;
  loading.value = true;
  failed.value = false;
  try {
    const route = tab.value === "subscriptions" ? subscribeView.value : tab.value;
    const response = await api<Page<Item>>(
      personalKnowledgePath + "/" + route,
      route === "search"
        ? { method: "post", data: { ...applied.value, offset: start } }
        : { params: { offset: start } }
    );
    if (request !== sequence) return;
    items.value = response.items;
    offset.value = start;
    more.value = response.has_more;
  } catch {
    if (request !== sequence) return;
    items.value = [];
    more.value = false;
    failed.value = true;
  } finally {
    if (request === sequence) loading.value = false;
  }
}
function changeTab() {
  items.value = [];
  offset.value = 0;
  more.value = false;
  void load(0);
}
function runSearch() {
  applied.value = { ...filters, q: filters.q.trim() };
  void load(0);
}
function executeSaved(item: SavedSearch) {
  Object.assign(filters, item.filters);
  tab.value = "search";
  items.value = [];
  offset.value = 0;
  runSearch();
}
async function perform(task: () => Promise<void>) {
  if (saving.value) return;
  saving.value = true;
  try {
    await task();
  } catch {
    /* The request client shows the authorization or validation error. */
  } finally {
    saving.value = false;
  }
}
function favorite(item: KnowledgePublication) {
  void perform(async () => {
    item.favorite_id = await toggleKnowledgeFavorite(item);
  });
}
function addSubscription() {
  const projectId = props.project?.id;
  if (!projectId) return;
  void perform(async () => {
    await subscribeKnowledge(projectId);
    ElMessage.success("已订阅项目更新");
    await load(0);
  });
}
function remove(kind: "favorites" | "subscriptions" | "searches", id: number) {
  void perform(async () => {
    await removeKnowledgePreference(kind, id);
    await load(offset.value);
  });
}
async function saveSearch() {
  const snapshot = { ...filters, q: filters.q.trim() };
  const name = await actionReason("保存为常用检索", "输入检索名称", 60);
  if (name)
    void perform(async () => {
      await api(personalKnowledgePath + "/searches", {
        method: "post",
        data: { name, filters: snapshot },
      });
      ElMessage.success("已保存常用检索");
    });
}
watch(
  () => props.active,
  (active) => {
    if (active) void load(offset.value);
  }
);
onMounted(() => {
  if (props.active) void load(0);
});
</script>

<style scoped>
.personal-knowledge {
  display: grid;
  gap: 12px;
  overflow-wrap: anywhere;
}
.fields {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 235px), 1fr));
}
.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.controls :deep(.el-button) {
  margin: 0;
  height: auto;
  min-height: 32px;
  white-space: normal;
  text-align: left;
}
.entry {
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  padding: 12px;
  margin-top: 8px;
}
.entry p {
  margin: 4px 0 8px;
  color: var(--el-text-color-secondary);
}
.hint {
  color: var(--el-text-color-secondary);
}
</style>
