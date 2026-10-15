<template>
  <ElDialog
    v-model="visible"
    title="添加文件"
    width="min(860px, calc(100vw - 32px))"
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :before-close="beforeClose"
    @closed="reset"
  >
    <div class="upload-dialog-tabs">
      <span class="upload-dialog-tab is-active"
        ><ElIcon><Upload /></ElIcon>上传文件</span
      >
      <span class="upload-dialog-tab is-disabled"
        ><ElIcon><FolderOpened /></ElIcon>上传文件夹</span
      >
      <span class="upload-dialog-tab is-disabled"
        ><ElIcon><Link /></ElIcon>解析 URL</span
      >
      <span class="upload-dialog-tab is-disabled"
        ><ElIcon><Folder /></ElIcon>工作区</span
      >
      <ElCheckbox v-model="autoIndex" class="auto-index-checkbox">上传后自动入库</ElCheckbox>
    </div>

    <section class="ocr-panel" v-loading="optionsLoading">
      <div class="ocr-panel-header">
        <div>
          <div class="ocr-label">OCR 引擎（仅应用于 PDF/图片文件）</div>
          <p class="ocr-hint">
            <span class="ocr-status-dot" :class="{ 'is-ready': availableEngines.length }" />
            已检测 {{ engines.length }} 个引擎，{{ availableEngines.length }} 个可用
          </p>
        </div>
        <ElButton text type="primary" :icon="Refresh" :loading="optionsLoading" @click="loadHealth">
          重新检测
        </ElButton>
      </div>
      <ElSelect
        v-model="selectedEngine"
        placeholder="暂无可用 OCR 引擎"
        class="w-full"
        popper-class="ocr-engine-select-popper"
        :disabled="optionsLoading || !availableEngines.length"
      >
        <ElOption
          v-for="engine in sortedEngines"
          :key="engine.value"
          :label="engine.label"
          :value="engine.value"
          :disabled="!engine.available"
        >
          <div class="ocr-engine-option" :class="{ 'is-unavailable': !engine.available }">
            <div class="ocr-engine-option-main">
              <span class="ocr-engine-name">{{ engine.label }}</span>
              <ElTag size="small" effect="light" :type="engine.available ? 'success' : 'danger'">
                {{ engine.available ? "可用" : "不可用" }}
              </ElTag>
            </div>
          </div>
        </ElOption>
      </ElSelect>
    </section>

    <section v-if="autoIndex" class="chunk-panel">
      <div class="chunk-panel-title">自动入库分块配置</div>
      <div class="chunk-panel-hint">仅作用于本次上传并自动入库的文件</div>
      <ChunkConfigFields v-model="chunkConfig" :presets="chunkPresets" />
    </section>

    <ElUpload
      ref="uploadRef"
      v-model:file-list="files"
      drag
      multiple
      :auto-upload="false"
      :accept="acceptedTypes"
      :disabled="submitting"
      :on-change="handleFileChange"
      class="knowledge-file-upload"
    >
      <ElIcon class="upload-icon"><UploadFilled /></ElIcon>
      <div class="el-upload__text">点击或将文件拖拽到此处</div>
      <template #tip>
        <div class="el-upload__tip">
          支持类型：{{ supportedTypesText || "加载中..." }}，单个文件不超过 100 MB
        </div>
      </template>
    </ElUpload>

    <template #footer>
      <ElButton :disabled="submitting" @click="visible = false">取消</ElButton>
      <ElButton type="primary" :loading="submitting" :disabled="!canSubmit" @click="submit">
        {{ submitting ? `正在处理 ${progress}/${files.length}` : "添加到知识库" }}
      </ElButton>
    </template>
  </ElDialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  UploadFile,
  UploadFiles,
  UploadInstance,
  UploadRawFile,
  UploadUserFile,
} from "element-plus";
import { Folder, FolderOpened, Link, Refresh, Upload, UploadFilled } from "@element-plus/icons-vue";
import KnowledgeBaseAPI, {
  type AddKnowledgeDocumentsResult,
  type ChunkingConfig,
  type ChunkPreset,
  type OcrEngineHealth,
  type OcrEngineOption,
} from "@/api/module_knowledge/knowledge_base";
import ChunkConfigFields from "./ChunkConfigFields.vue";

const props = defineProps<{ kbId: string }>();
const emit = defineEmits<{ success: [task: AddKnowledgeDocumentsResult] }>();
const visible = defineModel<boolean>({ default: false });

const uploadRef = ref<UploadInstance>();
const files = ref<UploadUserFile[]>([]);
const autoIndex = ref(false);
const optionsLoading = ref(false);
const submitting = ref(false);
const progress = ref(0);
const selectedEngine = ref("");
const supportedTypes = ref<string[]>([]);
const engines = ref<Array<{ label: string; value: string; available: boolean }>>([]);
const chunkPresets = ref<ChunkPreset[]>([]);
const defaultChunkConfig = (): ChunkingConfig => ({
  chunk_preset_id: "general",
  chunk_parser_config: {
    chunk_token_num: 512,
    overlapped_percent: 0,
    delimiter: "\\n",
    language: "Chinese",
  },
});
const chunkConfig = ref<ChunkingConfig>(defaultChunkConfig());

const acceptedTypes = computed(() => supportedTypes.value.join(","));
const supportedTypesText = computed(() => supportedTypes.value.join("、"));
const availableEngines = computed(() => engines.value.filter((item) => item.available));
const sortedEngines = computed(() =>
  [...engines.value].sort((a, b) => Number(b.available) - Number(a.available))
);
const canSubmit = computed(() => !!props.kbId && files.value.length > 0 && !submitting.value);

function normalizeEngine(engine: OcrEngineOption, health?: OcrEngineHealth) {
  return {
    value: engine.engine_id,
    label: engine.label || engine.name || engine.engine_id,
    available: health?.status === "healthy",
  };
}

async function loadOptions() {
  optionsLoading.value = true;
  try {
    const [ocrResponse, typesResponse, presetsResponse, healthResponse] = await Promise.all([
      KnowledgeBaseAPI.getOcrEngineOptions(),
      KnowledgeBaseAPI.getSupportedFileTypes(),
      KnowledgeBaseAPI.getChunkPresets(),
      KnowledgeBaseAPI.getOcrHealth().catch(() => undefined),
    ]);
    const options = ocrResponse.data.data;
    const health = healthResponse?.data.data?.health || {};
    engines.value = (options.engines || []).map((item) =>
      normalizeEngine(item, health[item.engine_id])
    );
    supportedTypes.value = typesResponse.data.data || [];
    chunkPresets.value = presetsResponse.data.data || [];
    const preferred = engines.value.find(
      (item) => item.value === options.default_engine && item.available
    );
    selectedEngine.value = preferred?.value || availableEngines.value[0]?.value || "";
  } finally {
    optionsLoading.value = false;
  }
}

async function loadHealth() {
  if (!engines.value.length) return loadOptions();
  optionsLoading.value = true;
  try {
    const response = await KnowledgeBaseAPI.getOcrHealth();
    const health = response.data.data?.health || {};
    engines.value = engines.value.map((item) =>
      normalizeEngine({ engine_id: item.value, label: item.label }, health[item.value])
    );
    if (!availableEngines.value.some((item) => item.value === selectedEngine.value)) {
      selectedEngine.value = availableEngines.value[0]?.value || "";
    }
  } finally {
    optionsLoading.value = false;
  }
}

function handleFileChange(file: UploadFile, fileList: UploadFiles) {
  const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
  const invalidType = supportedTypes.value.length > 0 && !supportedTypes.value.includes(extension);
  const tooLarge = (file.size || 0) > 100 * 1024 * 1024;
  if (invalidType || tooLarge) {
    files.value = fileList.filter((item) => item.uid !== file.uid);
    ElMessage.warning(
      invalidType ? `暂不支持 ${extension} 类型的文件` : `${file.name} 超过 100 MB`
    );
  }
}

async function submit() {
  const rawFiles = files.value
    .map((item) => item.raw)
    .filter((item): item is UploadRawFile => !!item);
  if (!rawFiles.length) return ElMessage.warning("请选择需要上传的文件");

  submitting.value = true;
  progress.value = 0;
  try {
    const uploaded = [];
    for (const file of rawFiles) {
      const fileItem = files.value.find((item) => item.uid === file.uid);
      if (fileItem) {
        fileItem.status = "uploading";
        fileItem.percentage = 0;
      }
      try {
        const response = await KnowledgeBaseAPI.uploadDocumentFile(
          props.kbId,
          file,
          (percentage) => {
            if (fileItem) fileItem.percentage = percentage;
          }
        );
        if (fileItem) {
          fileItem.status = "success";
          fileItem.percentage = 100;
        }
        uploaded.push(response.data.data);
        progress.value += 1;
      } catch (error) {
        if (fileItem) fileItem.status = "fail";
        throw error;
      }
    }
    const items = uploaded.map((item) => item.file_path);
    const taskResponse = await KnowledgeBaseAPI.addDocuments(props.kbId, {
      items,
      params: {
        content_type: "file",
        content_hashes: Object.fromEntries(
          uploaded.map((item) => [item.file_path, item.content_hash])
        ),
        file_sizes: Object.fromEntries(uploaded.map((item) => [item.file_path, item.size])),
        ...(selectedEngine.value ? { ocr_engine: selectedEngine.value } : {}),
        auto_index: autoIndex.value,
        ...(autoIndex.value
          ? {
              chunk_preset_id: chunkConfig.value.chunk_preset_id,
              chunk_parser_config: { ...chunkConfig.value.chunk_parser_config },
            }
          : {}),
      },
    });
    const task = taskResponse.data.data;
    if (!task?.task_id || !["queued", "success"].includes(task.status || "")) {
      throw new Error(task?.message || "文档处理任务提交失败");
    }
    ElMessage.success(task.message || `${uploaded.length} 个文件已提交处理`);
    emit("success", task);
    visible.value = false;
  } finally {
    submitting.value = false;
  }
}

function beforeClose(done: () => void) {
  if (!submitting.value) done();
}

function reset() {
  uploadRef.value?.clearFiles();
  files.value = [];
  autoIndex.value = false;
  chunkConfig.value = defaultChunkConfig();
  progress.value = 0;
}

watch(visible, (value) => {
  if (value) loadOptions();
});
</script>

<style scoped lang="scss">
.upload-dialog-tabs {
  display: flex;
  align-items: center;
  gap: 28px;
  margin-bottom: 20px;
}
.upload-dialog-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--el-text-color-primary);
  font-size: 15px;
}
.upload-dialog-tab.is-active {
  color: var(--el-color-primary);
  font-weight: 600;
}
.upload-dialog-tab.is-disabled {
  color: var(--el-text-color-secondary);
}
.auto-index-checkbox {
  margin-left: auto;
  white-space: nowrap;
}
.ocr-panel {
  padding: 18px;
  margin-bottom: 20px;
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 10px;
  background: linear-gradient(
    135deg,
    var(--el-color-primary-light-9),
    var(--el-fill-color-lighter)
  );
}
.chunk-panel {
  padding: 18px;
  margin-bottom: 20px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 10px;
  background: var(--el-fill-color-extra-light);
}
.chunk-panel-title {
  color: var(--el-text-color-primary);
  font-size: 15px;
  font-weight: 600;
}
.chunk-panel-hint {
  margin: 4px 0 14px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.ocr-panel-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.ocr-label {
  color: var(--el-text-color-primary);
  font-size: 15px;
  font-weight: 600;
}
.ocr-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 0 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.ocr-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--el-color-danger);
  box-shadow: 0 0 0 3px var(--el-color-danger-light-8);
}
.ocr-status-dot.is-ready {
  background: var(--el-color-success);
  box-shadow: 0 0 0 3px var(--el-color-success-light-8);
}
:global(.ocr-engine-select-popper .el-select-dropdown__item) {
  height: auto;
  min-height: 48px;
  padding: 7px 14px;
  line-height: normal;
}
:global(.ocr-engine-select-popper .el-select-dropdown__item.is-disabled) {
  opacity: 1;
}
:global(.ocr-engine-option-main) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
:global(.ocr-engine-name) {
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.knowledge-file-upload,
.knowledge-file-upload :deep(.el-upload),
.knowledge-file-upload :deep(.el-upload-dragger) {
  width: 100%;
}
.knowledge-file-upload :deep(.el-upload-dragger) {
  padding: 34px 20px;
}
.upload-icon {
  margin-bottom: 10px;
  color: var(--el-color-primary);
  font-size: 32px;
}
@media (max-width: 680px) {
  .upload-dialog-tabs {
    flex-wrap: wrap;
    gap: 14px;
  }
  .auto-index-checkbox {
    width: 100%;
    margin-left: 0;
  }
}
</style>
