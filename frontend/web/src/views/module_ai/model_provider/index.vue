<template>
  <div class="fa-full-height">
    <FaSearchBarWithAudit
      v-show="showSearchBar"
      ref="searchBarRef"
      v-model="searchForm"
      :items="businessSearchItems"
      :rules="searchBarRules"
      :is-expand="false"
      :show-expand="true"
      :show-reset="true"
      :show-search="true"
      :disabled-search="false"
      :default-expanded="false"
      @search="handleSearch"
      @reset="onResetSearch"
    />

    <ElCard class="fa-table-card" :style="{ 'margin-top': showSearchBar ? '12px' : '0' }">
      <FaTableHeader
        v-model:columns="columnChecks"
        v-model:showSearchBar="showSearchBar"
        :loading="loading"
        @refresh="refreshData"
      >
        <template #left>
          <FaTableHeaderLeft
            :remove-ids="selectedIds"
            :perm-create="['module_model_provider:model_provider:create']"
            :perm-import="['module_model_provider:model_provider:import']"
            :perm-export="['module_model_provider:model_provider:export']"
            :perm-delete="['module_model_provider:model_provider:delete']"
            :perm-patch="['module_model_provider:model_provider:patch']"
            :delete-loading="batchDeleting"
            :create-loading="createLoading"
            @add="handleAdd"
            @import="openImport"
            @export="openExport"
            @delete="handleBatchDelete"
            @more="runBatchStatus"
          />
        </template>
      </FaTableHeader>

      <FaTable
        ref="faTableRef"
        :loading="loading"
        :data="data"
        :columns="columns"
        :pagination="pagination"
        @selection-change="onTableSelectionChange"
        @pagination:size-change="handleSizeChange"
        @pagination:current-change="handleCurrentChange"
      />
    </ElCard>

    <FaDialog
      v-model="dialogVisible.visible"
      :title="dialogVisible.title"
      width="920px"
      dialog-class="crud-embed-dialog"
      modal-class="crud-embed-dialog"
      :form-mode="dialogVisible.type"
      :confirm-loading="submitLoading"
      @cancel="handleCloseDialog"
      @confirm="dialogVisible.type === 'detail' ? handleCloseDialog() : handleSubmit()"
    >
      <template v-if="dialogVisible.type === 'detail'">
        <FaDescriptions
          :column="4"
          :data="detailFormData"
          :items="detailItems"
          max-height="70vh"
        />
      </template>
      <template v-else>
        <FaForm
          :key="formRenderKey"
          scrollbar
          max-height="70vh"
          ref="dataFormRef"
          v-model="formData"
          :items="dialogFormItems"
          :rules="rules"
          label-suffix=":"
          :label-width="100"
          label-position="right"
          :span="24"
          :gutter="16"
          :show-reset="false"
          :show-submit="false"
          class="crud-dialog-art-form"
        />
        </ElScrollbar>
      </template>

      <template #footer>
        <div class="dialog-footer" style="padding-right: var(--el-dialog-padding-primary)">
          <ElButton @click="handleCloseDialog">取消</ElButton>
          <ElButton v-if="dialogVisible.type !== 'detail'" type="primary" @click="handleSubmit">
            确定
          </ElButton>
          <ElButton v-else type="primary" @click="handleCloseDialog">确定</ElButton>
        </div>
      </template>
    </FaDialog>

    <FaImportDialog
      v-model="importVisible"
      :content-config="importContentConfig"
      default-template-file-name="model_provider_import_template.xlsx"
      @upload="handleCrudImportUpload"
    />

    <FaExportDialog
      v-model="exportVisible"
      :content-config="exportContentConfig"
      :query-params="exportQueryParams"
      :page-data="data"
      :selection-data="selectedRows"
    />
  </div>
</template>

<script setup lang="ts">
import { h, computed, ref, reactive, onMounted } from "vue";
import { useAuth } from "@/hooks/core/useAuth";
import { renderTableOperationCell, type TableOperationAction } from "@/utils/table";
import { useTable } from "@/hooks/core/useTable";
import { useImportExport } from "@/hooks/core/useImportExport";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { cleanEmptyArrayParams, stripPaginationParams } from "@/utils/query";
import type { IContentConfig, IObject } from "@/components/modal/types";
import type { AuditSearchFormParams } from "@/components/forms/fa-search-bar/auditSearchFormItems";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type { ColumnOption } from "@/types/component";
import ModelProviderAPI, {
  type ModelProviderForm,
  type ModelProviderPageQuery,
  type ModelProviderTable,
} from "@/api/module_model_provider/model_provider";
import { ElTag, ElMessage } from "element-plus";
import { useDictStore } from "@/stores/modules/dict";
import { ResultEnum } from "@/enums/api/result.enum";

defineOptions({
  name: "ModelProvider",
  inheritAttrs: false,
});

const { hasAuth } = useAuth();
const dictStore = useDictStore();

type ModelProviderSearchFormParams = {
  provider_id?: string;
  display_name?: string;
  provider_type?: string;
  default_protocal?: string;
  base_url?: string;
  models_endpoint?: string;
  embedding_base_url?: string;
  embedding_models_endpoint?: string;
  rerank_base_url?: string;
  rerank_models_endpoint?: string;
  api_key_env?: string;
  api_key?: string;
  capabilities?: string;
  enabled_models?: string;
  headers_json?: string;
  extra_json?: string;
  is_enabled?: string;
  is_builtin?: string;
  is_deleted?: string;
  deleted_time?: string;
  deleted_id?: string;
} & AuditSearchFormParams;

function normalizeModelProviderQuery(params: Record<string, unknown>): ModelProviderPageQuery {
  const p = { ...params } as Record<string, unknown>;
  if (Array.isArray(p.created_time) && p.created_time.length === 0) p.created_time = undefined;
  if (Array.isArray(p.updated_time) && p.updated_time.length === 0) p.updated_time = undefined;
  return p as unknown as ModelProviderPageQuery;
}

const searchForm = ref<ModelProviderSearchFormParams>({
  provider_id: undefined,
  display_name: undefined,
  provider_type: undefined,
  default_protocal: undefined,
  base_url: undefined,
  models_endpoint: undefined,
  embedding_base_url: undefined,
  embedding_models_endpoint: undefined,
  rerank_base_url: undefined,
  rerank_models_endpoint: undefined,
  api_key_env: undefined,
  api_key: undefined,
  capabilities: undefined,
  enabled_models: undefined,
  headers_json: undefined,
  extra_json: undefined,
  is_enabled: undefined,
  is_builtin: undefined,
  is_deleted: undefined,
  deleted_time: undefined,
  deleted_id: undefined,
  created_id: undefined,
  updated_id: undefined,
  created_time: [],
  updated_time: [],
});

/** 搜索区域默认展开展示 */
const showSearchBar = ref(true);

const searchBarRef = ref<InstanceType<typeof FaSearchBarWithAudit> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const statusOptions = ref([
  { label: "启用", value: 0 },
  { label: "停用", value: 1 },
]);

/** 业务搜索项（审计四字段由 FaSearchBarWithAudit 自动追加） */
const businessSearchItems = computed(() => [
  {
    label: "供应商稳定表示",
    key: "provider_id",
    type: "input",
    placeholder: "请输入供应商稳定表示",
    clearable: true,
    span: 6,
  },
  {
    label: "展示名称",
    key: "display_name",
    type: "input",
    placeholder: "请输入展示名称",
    clearable: true,
    span: 6,
  },
  {
    label: "默认协议，如openai_compatible",
    key: "default_protocal",
    type: "input",
    placeholder: "请输入默认协议，如openai_compatible",
    clearable: true,
    span: 6,
  },
  {
    label: "聊天/通用模型列表端点",
    key: "models_endpoint",
    type: "input",
    placeholder: "请输入聊天/通用模型列表端点",
    clearable: true,
    span: 6,
  },
  {
    label: "Embedding 模型列表端点",
    key: "embedding_models_endpoint",
    type: "input",
    placeholder: "请输入Embedding 模型列表端点",
    clearable: true,
    span: 6,
  },
  {
    label: "Rerank 模型请求基础 URL",
    key: "rerank_base_url",
    type: "input",
    placeholder: "请输入Rerank 模型请求基础 URL",
    clearable: true,
    span: 6,
  },
  {
    label: "Rerank 模型列表端点",
    key: "rerank_models_endpoint",
    type: "input",
    placeholder: "请输入Rerank 模型列表端点",
    clearable: true,
    span: 6,
  },
  {
    label: "API Key 环境变量名",
    key: "api_key_env",
    type: "input",
    placeholder: "请输入API Key 环境变量名",
    clearable: true,
    span: 6,
  },
  {
    label: "支持能力： chat/embedding/rerank",
    key: "capabilities",
    type: "input",
    placeholder: "请输入支持能力： chat/embedding/rerank",
    clearable: true,
    span: 6,
  },
  {
    label: "已启用模型配置对象",
    key: "enabled_models",
    type: "input",
    placeholder: "请输入已启用模型配置对象",
    clearable: true,
    span: 6,
  },
  {
    label: "额外请求头",
    key: "headers_json",
    type: "input",
    placeholder: "请输入额外请求头",
    clearable: true,
    span: 6,
  },
  {
    label: "扩展配置",
    key: "extra_json",
    type: "input",
    placeholder: "请输入扩展配置",
    clearable: true,
    span: 6,
  },
  {
    label: "供应商是否启用",
    key: "is_enabled",
    type: "input",
    placeholder: "请输入供应商是否启用",
    clearable: true,
    span: 6,
  },
  {
    label: "是否内置",
    key: "is_builtin",
    type: "input",
    placeholder: "请输入是否内置",
    clearable: true,
    span: 6,
  },
  {
    label: "是否已删除(0:未删除 1:已删除)",
    key: "is_deleted",
    type: "input",
    placeholder: "请输入是否已删除(0:未删除 1:已删除)",
    clearable: true,
    span: 6,
  },
  {
    label: "删除时间",
    key: "deleted_time",
    type: "date-picker",
    props: {
      type: "date",
      valueFormat: "YYYY-MM-DD",
      clearable: true,
      placeholder: "请选择删除时间",
    },
    span: 6,
  },
  {
    label: "删除人ID",
    key: "deleted_id",
    type: "input",
    placeholder: "请输入删除人ID",
    clearable: true,
    span: 6,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const selectedRows = ref<ModelProviderTable[]>([]);
const selectedIds = computed(() =>
  selectedRows.value.map((r) => r.id).filter((id): id is number => id != null && !Number.isNaN(id))
);
const batchDeleting = ref(false);
const createLoading = ref(false);

function onTableSelectionChange(rows: ModelProviderTable[]) {
  selectedRows.value = rows;
}

const PK = "id" as const;

const {
  columns,
  columnChecks,
  data,
  loading,
  pagination,
  searchParams,
  getData,
  replaceSearchParams,
  resetSearchParams,
  handleSizeChange,
  handleCurrentChange,
  refreshData,
  refreshCreate,
  refreshUpdate,
  refreshRemove,
} = useTable({
  core: {
    apiFn: ModelProviderAPI.getModelProviderList,
    apiParams: {
      page_no: 1,
      page_size: 10,
    },
    columnsFactory: (): ColumnOption<ModelProviderTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { prop: "provider_id", label: "供应商稳定表示", minWidth: 120, showOverflowTooltip: true },
      { prop: "display_name", label: "展示名称", minWidth: 120, showOverflowTooltip: true },
      { prop: "provider_type", label: "供应商适配类型，默认openai", minWidth: 120, showOverflowTooltip: true },
      { prop: "default_protocal", label: "默认协议，如openai_compatible", minWidth: 120, showOverflowTooltip: true },
      { prop: "base_url", label: "模型请求基础 URL", minWidth: 120, showOverflowTooltip: true },
      { prop: "models_endpoint", label: "聊天/通用模型列表端点", minWidth: 120, showOverflowTooltip: true },
      { prop: "embedding_base_url", label: "Embedding 模型请求基础 URL", minWidth: 120, showOverflowTooltip: true },
      { prop: "embedding_models_endpoint", label: "Embedding 模型列表端点", minWidth: 120, showOverflowTooltip: true },
      { prop: "rerank_base_url", label: "Rerank 模型请求基础 URL", minWidth: 120, showOverflowTooltip: true },
      { prop: "rerank_models_endpoint", label: "Rerank 模型列表端点", minWidth: 120, showOverflowTooltip: true },
      { prop: "api_key_env", label: "API Key 环境变量名", minWidth: 120, showOverflowTooltip: true },
      { prop: "api_key", label: "直接配置的 API Key", minWidth: 120, showOverflowTooltip: true },
      { prop: "capabilities", label: "支持能力： chat/embedding/rerank", minWidth: 120, showOverflowTooltip: true },
      { prop: "enabled_models", label: "已启用模型配置对象", minWidth: 120, showOverflowTooltip: true },
      { prop: "headers_json", label: "额外请求头", minWidth: 120, showOverflowTooltip: true },
      { prop: "extra_json", label: "扩展配置", minWidth: 120, showOverflowTooltip: true },
      {
        prop: "is_enabled",
        label: "供应商是否启用",
        width: 80,
        formatter: (row: ModelProviderTable) =>
          h(ElTag, { type: row.is_enabled ? "success" : "danger" }, () =>
            row.is_enabled ? "是" : "否"
          ),
      },
      {
        prop: "is_builtin",
        label: "是否内置",
        width: 80,
        formatter: (row: ModelProviderTable) =>
          h(ElTag, { type: row.is_builtin ? "success" : "danger" }, () =>
            row.is_builtin ? "是" : "否"
          ),
      },
      {
        prop: "is_deleted",
        label: "是否已删除(0:未删除 1:已删除)",
        width: 80,
        formatter: (row: ModelProviderTable) =>
          h(ElTag, { type: row.is_deleted ? "success" : "danger" }, () =>
            row.is_deleted ? "是" : "否"
          ),
      },
      { prop: "created_time", label: "创建时间", width: 168, showOverflowTooltip: true },
      { prop: "updated_time", label: "更新时间", width: 168, showOverflowTooltip: true },
      { prop: "deleted_time", label: "删除时间", minWidth: 120, showOverflowTooltip: true },
      {
        prop: "created_by",
        label: "创建人ID",
        minWidth: 100,
        formatter: (row: ModelProviderTable) => row.created_by?.name ?? "—",
      },
      {
        prop: "updated_by",
        label: "更新人ID",
        minWidth: 100,
        formatter: (row: ModelProviderTable) => row.updated_by?.name ?? "—",
      },
      { prop: "deleted_id", label: "删除人ID", minWidth: 120, showOverflowTooltip: true },
      {
        prop: "operation",
        label: "操作",
        width: 220,
        fixed: "right",
        align: "right",
        formatter: (row: ModelProviderTable) => formatOperationCell(row),
      },
    ],
  },
});

/** 供 FaImportDialog / FaExportDialog 的列配置 */
const crudCols = computed(() =>
  columns.value.map((c: ColumnOption<ModelProviderTable>) => {
    const t = (c as { type?: string }).type;
    return {
      prop: c.prop,
      label: c.label,
      type: t === "selection" ? ("selection" as const) : ("default" as const),
      show: true,
    };
  })
);

const exportQueryParams = computed(() => {
  const sp = { ...(searchParams as object) } as Record<string, unknown>;
  delete sp.current;
  delete sp.size;
  delete sp.page_no;
  delete sp.page_size;
  return normalizeModelProviderQuery(sp);
});

const importContentConfig = computed<IContentConfig>(() => ({
  permPrefix: "module_model_provider:model_provider",
  cols: crudCols.value,
  indexAction: async () => ({}),
  importTemplate: () => ModelProviderAPI.downloadTemplateModelProvider(),
}));

const exportContentConfig = computed(() => ({
  permPrefix: "module_model_provider:model_provider",
  cols: crudCols.value,
  exportsBlobAction: async (params: IObject) => {
    const merged = normalizeModelProviderQuery({
      ...(exportQueryParams.value as unknown as Record<string, unknown>),
      ...params,
    } as Record<string, unknown>);
    const res = await ModelProviderAPI.exportModelProvider(merged as ModelProviderPageQuery);
    return res.data as Blob;
  },
}));

const { dialogVisible } = useCrudDialog();

const detailFormData = ref<ModelProviderTable>({});

const detailItems: import("@/components/others/fa-descriptions/index.vue").DescriptionsItem[] = [
  { label: "供应商稳定表示", prop: "provider_id" },
  { label: "展示名称", prop: "display_name" },
  { label: "供应商适配类型，默认openai", prop: "provider_type" },
  { label: "默认协议，如openai_compatible", prop: "default_protocal" },
  { label: "模型请求基础 URL", prop: "base_url" },
  { label: "聊天/通用模型列表端点", prop: "models_endpoint" },
  { label: "Embedding 模型请求基础 URL", prop: "embedding_base_url" },
  { label: "Embedding 模型列表端点", prop: "embedding_models_endpoint" },
  { label: "Rerank 模型请求基础 URL", prop: "rerank_base_url" },
  { label: "Rerank 模型列表端点", prop: "rerank_models_endpoint" },
  { label: "API Key 环境变量名", prop: "api_key_env" },
  { label: "直接配置的 API Key", prop: "api_key" },
  { label: "支持能力： chat/embedding/rerank", prop: "capabilities" },
  { label: "已启用模型配置对象", prop: "enabled_models" },
  { label: "额外请求头", prop: "headers_json" },
  { label: "扩展配置", prop: "extra_json" },
  { label: "供应商是否启用", prop: "is_enabled" },
  { label: "是否内置", prop: "is_builtin" },
  { label: "是否已删除(0:未删除 1:已删除)", prop: "is_deleted" },
  { label: "创建时间", prop: "created_time" },
  { label: "更新时间", prop: "updated_time" },
  { label: "删除时间", prop: "deleted_time" },
  { label: "创建人", prop: "created_by.name" },
  { label: "更新人", prop: "updated_by.name" },
  { label: "删除人ID", prop: "deleted_id" },
];

const formData = ref<ModelProviderForm>({
  provider_id: undefined,
  display_name: undefined,
  provider_type: undefined,
  default_protocal: undefined,
  base_url: undefined,
  models_endpoint: undefined,
  embedding_base_url: undefined,
  embedding_models_endpoint: undefined,
  rerank_base_url: undefined,
  rerank_models_endpoint: undefined,
  api_key_env: undefined,
  api_key: undefined,
  capabilities: undefined,
  enabled_models: undefined,
  headers_json: undefined,
  extra_json: undefined,
  is_enabled: false,
  is_builtin: false,
});

const rules = reactive({
  provider_id: [{ required: true, message: "请填写供应商稳定表示", trigger: "blur" }],
  display_name: [{ required: true, message: "请填写展示名称", trigger: "blur" }],
  provider_type: [{ required: false, message: "请填写供应商适配类型，默认openai", trigger: "blur" }],
  default_protocal: [{ required: false, message: "请填写默认协议，如openai_compatible", trigger: "blur" }],
  base_url: [{ required: true, message: "请填写模型请求基础 URL", trigger: "blur" }],
  models_endpoint: [{ required: false, message: "请填写聊天/通用模型列表端点", trigger: "blur" }],
  embedding_base_url: [{ required: false, message: "请填写Embedding 模型请求基础 URL", trigger: "blur" }],
  embedding_models_endpoint: [{ required: false, message: "请填写Embedding 模型列表端点", trigger: "blur" }],
  rerank_base_url: [{ required: false, message: "请填写Rerank 模型请求基础 URL", trigger: "blur" }],
  rerank_models_endpoint: [{ required: false, message: "请填写Rerank 模型列表端点", trigger: "blur" }],
  api_key_env: [{ required: false, message: "请填写API Key 环境变量名", trigger: "blur" }],
  api_key: [{ required: false, message: "请填写直接配置的 API Key", trigger: "blur" }],
  capabilities: [{ required: true, message: "请填写支持能力： chat/embedding/rerank", trigger: "blur" }],
  enabled_models: [{ required: true, message: "请填写已启用模型配置对象", trigger: "blur" }],
  headers_json: [{ required: false, message: "请填写额外请求头", trigger: "blur" }],
  extra_json: [{ required: false, message: "请填写扩展配置", trigger: "blur" }],
  is_enabled: [{ required: true, message: "请填写供应商是否启用", trigger: "blur" }],
  is_builtin: [{ required: true, message: "请填写是否内置", trigger: "blur" }],
});

const dialogFormItems = computed<FormItem[]>(() => [
  { key: "provider_id", label: "供应商稳定表示", type: "input", placeholder: "请输入供应商稳定表示" },
  { key: "display_name", label: "展示名称", type: "input", placeholder: "请输入展示名称" },
  { key: "provider_type", label: "供应商适配类型，默认openai", type: "select", placeholder: "请选择供应商适配类型，默认openai" },
  { key: "default_protocal", label: "默认协议，如openai_compatible", type: "input", placeholder: "请输入默认协议，如openai_compatible" },
  { key: "base_url", label: "模型请求基础 URL", type: "textarea", placeholder: "请输入模型请求基础 URL" },
  { key: "models_endpoint", label: "聊天/通用模型列表端点", type: "input", placeholder: "请输入聊天/通用模型列表端点" },
  { key: "embedding_base_url", label: "Embedding 模型请求基础 URL", type: "textarea", placeholder: "请输入Embedding 模型请求基础 URL" },
  { key: "embedding_models_endpoint", label: "Embedding 模型列表端点", type: "input", placeholder: "请输入Embedding 模型列表端点" },
  { key: "rerank_base_url", label: "Rerank 模型请求基础 URL", type: "input", placeholder: "请输入Rerank 模型请求基础 URL" },
  { key: "rerank_models_endpoint", label: "Rerank 模型列表端点", type: "input", placeholder: "请输入Rerank 模型列表端点" },
  { key: "api_key_env", label: "API Key 环境变量名", type: "input", placeholder: "请输入API Key 环境变量名" },
  { key: "api_key", label: "直接配置的 API Key", type: "textarea", placeholder: "请输入直接配置的 API Key" },
  { key: "capabilities", label: "支持能力： chat/embedding/rerank", type: "input", placeholder: "请输入支持能力： chat/embedding/rerank" },
  { key: "enabled_models", label: "已启用模型配置对象", type: "input", placeholder: "请输入已启用模型配置对象" },
  { key: "headers_json", label: "额外请求头", type: "input", placeholder: "请输入额外请求头" },
  { key: "extra_json", label: "扩展配置", type: "input", placeholder: "请输入扩展配置" },
  { key: "is_enabled", label: "供应商是否启用", type: "input", placeholder: "请输入供应商是否启用" },
  { key: "is_builtin", label: "是否内置", type: "input", placeholder: "请输入是否内置" },
]);

const dataFormRef = ref<{
  resetFields: () => void;
  clearValidate: () => void;
  validate: (cb: (valid: boolean) => void) => void;
} | null>(null);
const submitLoading = ref(false);
const formRenderKey = ref(0);

const { importVisible, exportVisible, openImport, openExport } = useImportExport();

const initialFormData: ModelProviderForm = {
  provider_id: undefined,
  display_name: undefined,
  provider_type: undefined,
  default_protocal: undefined,
  base_url: undefined,
  models_endpoint: undefined,
  embedding_base_url: undefined,
  embedding_models_endpoint: undefined,
  rerank_base_url: undefined,
  rerank_models_endpoint: undefined,
  api_key_env: undefined,
  api_key: undefined,
  capabilities: undefined,
  enabled_models: undefined,
  headers_json: undefined,
  extra_json: undefined,
  is_enabled: false,
  is_builtin: false,
};

const handleSearch = async (params: ModelProviderSearchFormParams) => {
  await searchBarRef.value?.validate();
  replaceSearchParams({
    provider_id: params.provider_id,
    display_name: params.display_name,
    provider_type: params.provider_type,
    default_protocal: params.default_protocal,
    base_url: params.base_url,
    models_endpoint: params.models_endpoint,
    embedding_base_url: params.embedding_base_url,
    embedding_models_endpoint: params.embedding_models_endpoint,
    rerank_base_url: params.rerank_base_url,
    rerank_models_endpoint: params.rerank_models_endpoint,
    api_key_env: params.api_key_env,
    api_key: params.api_key,
    capabilities: params.capabilities,
    enabled_models: params.enabled_models,
    headers_json: params.headers_json,
    extra_json: params.extra_json,
    is_enabled: params.is_enabled,
    is_builtin: params.is_builtin,
    is_deleted: params.is_deleted,
    deleted_time: params.deleted_time,
    deleted_id: params.deleted_id,
    created_id: params.created_id ?? undefined,
    updated_id: params.updated_id ?? undefined,
    created_time:
      Array.isArray(params.created_time) && params.created_time.length === 2
        ? params.created_time
        : undefined,
    updated_time:
      Array.isArray(params.updated_time) && params.updated_time.length === 2
        ? params.updated_time
        : undefined,
  } as Record<string, unknown>);
  getData();
};

const onResetSearch = async () => {
  searchForm.value = {
    provider_id: undefined,
    display_name: undefined,
    provider_type: undefined,
    default_protocal: undefined,
    base_url: undefined,
    models_endpoint: undefined,
    embedding_base_url: undefined,
    embedding_models_endpoint: undefined,
    rerank_base_url: undefined,
    rerank_models_endpoint: undefined,
    api_key_env: undefined,
    api_key: undefined,
    capabilities: undefined,
    enabled_models: undefined,
    headers_json: undefined,
    extra_json: undefined,
    is_enabled: undefined,
    is_builtin: undefined,
    is_deleted: undefined,
    deleted_time: undefined,
    deleted_id: undefined,
    created_id: undefined,
    updated_id: undefined,
    created_time: [],
    updated_time: [],
  };
  await resetSearchParams();
};

function buildRowActions(row: ModelProviderTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "detail",
      label: "详情",
      artType: "view",
      perm: "module_model_provider:model_provider:detail",
      run: () => void openDetailDialog(row),
    },
    {
      key: "edit",
      label: "编辑",
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "module_model_provider:model_provider:update",
      run: () => void openEditDialog("edit", row),
    },
    {
      key: "delete",
      label: "删除",
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_model_provider:model_provider:delete",
      run: () => deleteRow(row),
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatOperationCell(row: ModelProviderTable) {
  return renderTableOperationCell(buildRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1",
  });
}

async function openDetailDialog(row: ModelProviderTable) {
  if (!row[PK]) return;
  const response = await ModelProviderAPI.getModelProviderDetail(row[PK] as number);
  dialogVisible.type = "detail";
  dialogVisible.title = "详情";
  detailFormData.value = response.data.data ?? { ...row };
  dialogVisible.visible = true;
}

async function handleAdd() {
  createLoading.value = true;
  try {
    await openEditDialog("add");
  } finally {
    createLoading.value = false;
  }
}

async function openEditDialog(type: "add" | "edit", row?: ModelProviderTable) {
  dialogVisible.type = type === "add" ? "create" : "update";
  if (type === "add") {
    dialogVisible.title = "新增模型供应商";
    Object.assign(formData.value, initialFormData);
    formData.value[PK] = undefined;
    formRenderKey.value += 1;
  } else if (row?.[PK]) {
    dialogVisible.title = "修改";
    formRenderKey.value += 1;
    const response = await ModelProviderAPI.getModelProviderDetail(row[PK] as number);
    Object.assign(formData.value, response.data.data);
  }
  dialogVisible.visible = true;
}

async function resetForm() {
  if (dataFormRef.value) {
    dataFormRef.value.resetFields();
    dataFormRef.value.clearValidate();
  }
  Object.assign(formData.value, initialFormData);
}

async function handleCloseDialog() {
  dialogVisible.visible = false;
  await resetForm();
}

async function handleSubmit() {
  dataFormRef.value?.validate(async (valid: boolean) => {
    if (!valid) return;
    const submitData = { ...formData.value };
    const id = formData.value[PK] as number | undefined;
    try {
      submitLoading.value = true;
      if (id) {
        await ModelProviderAPI.updateModelProvider(id, { [PK]: id, ...submitData });
        await refreshUpdate();
      } else {
        await ModelProviderAPI.createModelProvider(submitData);
        await refreshCreate();
      }
      dialogVisible.visible = false;
      await resetForm();
    } catch (error: unknown) {
      console.error(error);
    } finally {
      submitLoading.value = false;
    }
  });
}

const deleteRow = async (row: ModelProviderTable) => {
  if (!row[PK]) return;
  try {
    await ElMessageBox.confirm(
      `确定删除该模型供应商吗？此操作不可恢复！`,
      "删除确认",
      {
        confirmButtonText: "确定",
        cancelButtonText: "取消",
        type: "warning",
      }
    );
    await ModelProviderAPI.deleteModelProvider([row[PK] as number]);
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    ElMessage.info("已取消删除");
  }
};


async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (ids.length === 0) return;
  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${ids.length} 条数据吗？此操作不可恢复！`,
      "批量删除",
      {
        confirmButtonText: "确定",
        cancelButtonText: "取消",
        type: "warning",
      }
    );
    batchDeleting.value = true;
    await ModelProviderAPI.deleteModelProvider(ids);
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    ElMessage.info("已取消删除");
  } finally {
    batchDeleting.value = false;
  }
}

async function runBatchStatus(status: number) {
  const ids = selectedIds.value;
  if (ids.length === 0) {
    ElMessage.warning("请先在列表中勾选数据");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `确认对选中的 ${ids.length} 条数据${status === 0 ? "启用" : "停用"}？`,
      "批量设置",
      { confirmButtonText: "确定", cancelButtonText: "取消", type: "warning" }
    );
    await ModelProviderAPI.batchModelProvider({ ids, status });
    ElMessage.success("操作成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshData();
  } catch {
    // 用户取消
  }
}

async function handleCrudImportUpload(uploadFormData: FormData) {
  try {
    const res = await ModelProviderAPI.importModelProvider(uploadFormData);
    if (res.data.code !== ResultEnum.SUCCESS) {
      ElMessage.error(res.data.msg || "导入失败");
      return;
    }
    ElMessage.success(res.data.msg || "导入成功");
    importVisible.value = false;
    await refreshData();
  } catch (error) {
    console.error("[Import]", error);
    ElMessage.error("导入失败");
  }
}

onMounted(async () => {
  getData();
});
</script>

<style lang="scss" scoped></style>
