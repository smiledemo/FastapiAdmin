<template>
  <div class="query-section">
    <div class="search-box">
      <ElInput
        v-model="queryText"
        type="textarea"
        :autosize="{ minRows: 2, maxRows: 6 }"
        placeholder="输入查询内容..."
        resize="none"
        @keydown.enter.exact.prevent="runQuery"
      />
      <div class="search-actions">
        <span>Enter 检索知识库内容</span>
        <div class="action-buttons">
          <ElTooltip :content="showRawData ? '切换至格式化显示' : '切换至原始数据'">
            <ElButton
              circle
              :type="showRawData ? 'primary' : 'default'"
              @click="showRawData = !showRawData"
            >
              <ElIcon><Tickets /></ElIcon>
            </ElButton>
          </ElTooltip>
          <ElButton
            circle
            type="primary"
            :icon="Search"
            :loading="searchLoading"
            :disabled="!queryText.trim()"
            @click="runQuery"
          />
        </div>
      </div>
    </div>

    <div v-if="queryResult !== undefined" class="query-results">
      <pre v-if="showRawData" class="result-raw">{{ JSON.stringify(queryResult, null, 2) }}</pre>
      <template v-else>
        <ElEmpty v-if="queryResult.length === 0" description="未找到相关结果" />
        <template v-else>
          <div class="result-summary">
            <span>检索到 {{ queryResult.length }} 个相关文档块</span>
            <ElButton link type="primary" @click="queryResult = undefined">清空</ElButton>
          </div>
          <ElCard
            v-for="(chunk, index) in queryResult"
            :key="`${chunk.metadata?.chunk_id}-${index}`"
            shadow="never"
            class="result-item"
          >
            <div class="result-header">
              <ElTag size="small">#{{ index + 1 }}</ElTag>
              <span v-if="chunk.score !== undefined">相似度：{{ formatPercent(chunk.score) }}</span>
              <span v-if="chunk.rerank_score !== undefined"
                >重排序分数：{{ formatPercent(chunk.rerank_score) }}</span
              >
              <ElButton link type="primary" @click="toggleResultExpanded(index)">
                {{ expandedResults.has(index) ? "收起" : "展开" }}
              </ElButton>
            </div>
            <div
              class="result-content"
              :class="{ 'is-expanded': expandedResults.has(index) }"
            >
              {{ chunk.content }}
            </div>
            <div class="result-metadata">
              <span v-if="chunk.metadata?.source"
                ><strong>来源：</strong>{{ chunk.metadata.source }}</span
              >
              <span v-if="chunk.metadata?.file_id"
                ><strong>文件 ID：</strong>{{ chunk.metadata.file_id }}</span
              >
              <span v-if="chunk.metadata?.chunk_index !== undefined"
                ><strong>块索引：</strong>{{ chunk.metadata.chunk_index }}</span
              >
              <span v-if="chunk.distance !== undefined"
                ><strong>距离：</strong>{{ chunk.distance.toFixed(4) }}</span
              >
            </div>
          </ElCard>
        </template>
      </template>
    </div>

    <div v-else class="query-suggestions" v-loading="questionsLoading">
      <template v-if="questions.length">
        <div class="suggestions-title">示例问题</div>
        <button
          v-for="question in visibleQuestions"
          :key="question"
          class="suggestion-row"
          type="button"
          @click="useQuestion(question)"
        >
          <ElIcon><Search /></ElIcon><span>{{ question }}</span>
        </button>
      </template>
      <ElEmpty v-else-if="!questionsLoading" description="暂无示例问题" :image-size="72" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Search, Tickets } from "@element-plus/icons-vue";
import KnowledgeBaseAPI, { type KnowledgeQueryResult } from "@/api/module_knowledge/knowledge_base";

const props = defineProps<{ kbId: string }>();
const queryText = ref("");
const queryResult = ref<KnowledgeQueryResult[] | undefined>();
const showRawData = ref(false);
const searchLoading = ref(false);
const questionsLoading = ref(false);
const questions = ref<string[]>([]);
const expandedResults = ref(new Set<number>());
const visibleQuestions = computed(() => questions.value.slice(0, 10));

function formatPercent(value: number) {
  return `${(value * 100).toFixed(2)}%`;
}

async function loadQuestions() {
  if (!props.kbId) return;
  questionsLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getSampleQuestions(props.kbId);
    questions.value = response.data.data?.questions || [];
  } catch {
    questions.value = [];
  } finally {
    questionsLoading.value = false;
  }
}

async function runQuery() {
  const query = queryText.value.trim();
  if (!query || searchLoading.value) return;
  searchLoading.value = true;
  expandedResults.value = new Set();
  try {
    const response = await KnowledgeBaseAPI.queryTest(props.kbId, query);
    queryResult.value = response.data.data || [];
  } catch (error) {
    queryResult.value = undefined;
    ElMessage.error(error instanceof Error ? error.message : "检索失败");
  } finally {
    searchLoading.value = false;
  }
}

function toggleResultExpanded(index: number) {
  const next = new Set(expandedResults.value);
  if (next.has(index)) next.delete(index);
  else next.add(index);
  expandedResults.value = next;
}

function useQuestion(question: string) {
  queryText.value = question;
  void runQuery();
}

watch(
  () => props.kbId,
  () => {
    queryResult.value = undefined;
    void loadQuestions();
  }
);
onMounted(loadQuestions);
</script>

<style scoped lang="scss">
.query-section {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 16px;
  min-height: 0;
  padding: 20px 2px;
}
.search-box {
  padding: 14px 16px 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 12px;
  background: var(--el-bg-color);
  box-shadow: var(--el-box-shadow-light);
}
.search-box :deep(.el-textarea__inner) {
  padding: 0;
  border: 0;
  box-shadow: none;
}
.search-actions,
.result-summary,
.result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.search-actions {
  margin-top: 10px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.action-buttons {
  display: flex;
  gap: 10px;
}
.query-results {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  gap: 12px;
  overflow-y: auto;
  padding-right: 6px;
}
.result-raw {
  overflow: auto;
  padding: 16px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
  white-space: pre-wrap;
  word-break: break-word;
}
.result-summary {
  flex-shrink: 0;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--el-color-primary-light-9);
}
.result-item {
  flex-shrink: 0;
  border-radius: 10px;
}
.result-header {
  justify-content: flex-start;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.result-header .el-button {
  margin-left: auto;
}
.result-content {
  height: 220px;
  margin: 14px 0;
  overflow: auto;
  color: var(--el-text-color-primary);
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}
.result-content.is-expanded {
  height: auto;
  overflow: visible;
}
.result-metadata {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.query-suggestions {
  min-height: 220px;
}
.suggestions-title {
  margin-bottom: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.suggestion-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 10px;
  padding: 11px 12px;
  border: 0;
  border-radius: 8px;
  color: var(--el-text-color-regular);
  background: transparent;
  cursor: pointer;
  text-align: left;
}
.suggestion-row:hover {
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
</style>
