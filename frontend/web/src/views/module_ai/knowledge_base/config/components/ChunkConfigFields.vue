<template>
  <ElForm label-position="top" class="chunk-config-form">
    <ElFormItem label="分块策略">
      <ElSelect v-model="model.chunk_preset_id" class="w-full">
        <ElOption
          v-for="preset in presets"
          :key="preset.value"
          :label="preset.label"
          :value="preset.value"
        >
          <div class="preset-option">
            <span>{{ preset.label }}</span>
            <small>{{ preset.description }}</small>
          </div>
        </ElOption>
      </ElSelect>
    </ElFormItem>

    <div class="chunk-config-grid">
      <ElFormItem v-if="showTokenLimit" label="最大 Token 数">
        <ElInputNumber
          v-model="model.chunk_parser_config.chunk_token_num"
          :min="50"
          :max="4096"
          :step="50"
          controls-position="right"
        />
      </ElFormItem>
      <ElFormItem v-if="showMergeOptions" label="重叠比例（%）">
        <ElInputNumber
          v-model="model.chunk_parser_config.overlapped_percent"
          :min="0"
          :max="30"
          controls-position="right"
        />
      </ElFormItem>
      <ElFormItem v-if="showMergeOptions" label="分隔符">
        <ElInput
          v-model="model.chunk_parser_config.delimiter"
          maxlength="100"
          placeholder="例如：\n、\n\n 或自定义字符串"
        />
      </ElFormItem>
      <ElFormItem v-if="isQa" label="输出语言">
        <ElSelect v-model="model.chunk_parser_config.language" class="w-full">
          <ElOption label="中文" value="Chinese" />
          <ElOption label="English" value="English" />
        </ElSelect>
      </ElFormItem>
    </div>
  </ElForm>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { ChunkingConfig, ChunkPreset } from "@/api/module_knowledge/knowledge_base";

const props = defineProps<{ presets: ChunkPreset[] }>();
const model = defineModel<ChunkingConfig>({ required: true });

const isQa = computed(() => model.value.chunk_preset_id === "qa");
const showTokenLimit = computed(() => !isQa.value);
const showMergeOptions = computed(() =>
  ["general", "book", "laws", "separator"].includes(model.value.chunk_preset_id)
);
</script>

<style scoped lang="scss">
.chunk-config-form :deep(.el-form-item) {
  margin-bottom: 14px;
}
.chunk-config-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0 14px;
}
.chunk-config-grid :deep(.el-input-number) {
  width: 100%;
}
.preset-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.preset-option small {
  overflow: hidden;
  color: var(--el-text-color-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
@media (max-width: 680px) {
  .chunk-config-grid {
    grid-template-columns: 1fr;
  }
}
</style>
