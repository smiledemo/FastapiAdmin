<template>
  <div class="fa-full-height">
    <FaSearchBar
      v-show="showSearchBar"
      ref="searchBarRef"
      v-model="searchForm"
      :items="providerSearchItems"
      :rules="searchBarRules"
      :is-expand="false"
      :show-expand="false"
      :show-reset="true"
      :show-search="true"
      @search="handleSearch"
      @reset="onResetSearch"
    />

    <ElCard
      shadow="hover"
      class="fa-table-card"
      :style="{ 'margin-top': showSearchBar ? '12px' : '0' }"
    >
      <FaTableHeader
        v-model:columns="columnChecks"
        v-model:showSearchBar="showSearchBar"
        :loading="loading"
        @refresh="refreshData"
      >
        <template #left>
          <FaTableHeaderLeft
            :remove-ids="selectedIds"
            :perm-create="['module_model_provider:post:create']"
            :perm-delete="['module_model_provider:delete:delete']"
            :delete-loading="batchDeleting"
            @add="handleOpenProviderDialog('create')"
            @delete="handleBatchDelete"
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
      >
        <template #capabilities="{ row }">
          <div class="flex flex-wrap gap-1">
            <template v-if="normalizeCapabilities(row?.capabilities).length">
              <ElTag
                v-for="item in normalizeCapabilities(row?.capabilities)"
                :key="item"
                type="success"
                size="small"
              >
                {{ capabilityLabelMap[item] ?? item }}
              </ElTag>
            </template>
            <span v-else>-</span>
          </div>
        </template>
      </FaTable>
    </ElCard>

    <FaDialog
      v-model="dialogVisible.visible"
      :title="dialogVisible.title"
      width="860px"
      dialog-class="crud-embed-dialog"
      modal-class="crud-embed-dialog"
      :form-mode="dialogVisible.type"
      :confirm-loading="submitLoading"
      @cancel="handleCloseDialog"
      @confirm="dialogVisible.type === 'detail' ? handleCloseDialog() : handleSubmit()"
    >
      <template v-if="dialogVisible.type === 'detail'">
        <FaDescriptions
          :column="2"
          :data="detailFormData"
          :items="providerDetailItems"
          max-height="70vh"
        >
          <template #provider_id="{ row }">
            <ElTag type="primary">{{ row?.provider_id }}</ElTag>
          </template>
          <template #capabilities="{ row }">
            <div class="flex flex-wrap gap-1">
              <ElTag
                v-for="item in normalizeCapabilities(row?.capabilities)"
                :key="item"
                type="success"
              >
                {{ capabilityLabelMap[item] ?? item }}
              </ElTag>
            </div>
          </template>
          <template #is_enabled="{ row }">
            <ElTag :type="row?.is_enabled ? 'success' : 'info'">
              {{ row?.is_enabled ? "启用" : "停用" }}
            </ElTag>
          </template>
          <template #headers_json="{ row }">
            <FaJsonPretty v-if="row?.headers_json" :value="row.headers_json" height="120px" />
          </template>
          <template #extra_json="{ row }">
            <FaJsonPretty v-if="row?.extra_json" :value="row.extra_json" height="120px" />
          </template>
        </FaDescriptions>
      </template>
      <template v-else>
        <FaForm
          :key="providerFormRenderKey"
          ref="dataFormRef"
          v-model="formData"
          scrollbar
          max-height="70vh"
          :items="providerDialogFormItems"
          :rules="rules"
          label-suffix=":"
          :label-width="130"
          label-position="right"
          :span="24"
          :gutter="16"
          :show-reset="false"
          :show-submit="false"
          class="crud-dialog-art-form"
        />
      </template>
    </FaDialog>

    <ModelsDrawer
      v-if="modelsDrawerVisible && currentProvider"
      v-model="modelsDrawerVisible"
      :provider="currentProvider"
    />
  </div>
</template>

<script setup lang="ts">
import { useTable } from "@/hooks/core/useTable";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useCrudForm } from "@/hooks/core/useCrudForm";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { confirmBatchDelete, confirmDelete } from "@/hooks/core/useConfirm";
import { useAuth } from "@/hooks/core/useAuth";
import { renderTableOperationCell, type TableOperationAction } from "@/utils/table";
import type { ColumnOption } from "@/types/component";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import FaForm from "@/components/forms/fa-form/index.vue";
import FaJsonPretty from "@/components/others/fa-json-pretty/index.vue";
import ModelProviderAPI, {
  type ModelProviderForm,
  type ModelProviderPageQuery,
  type ModelProviderTable,
} from "@/api/module_ai/model-provider";
import ModelsDrawer from "./components/ModelsDrawer.vue";
import { ElMessage, ElTag } from "element-plus";

defineOptions({
  name: "ModelProvider",
  inheritAttrs: false,
});

const { hasAuth } = useAuth();

type ProviderSearchForm = {
  display_name?: string;
};

const capabilityLabelMap: Record<string, string> = {
  chat: "Chat",
  embedding: "Embedding",
  rerank: "Rerank",
};

const capabilityOptions = [
  { label: "Chat", value: "chat" },
  { label: "Embedding", value: "embedding" },
  { label: "Rerank", value: "rerank" },
];

const providerTypeOptions = [
  { label: "openai", value: "openai" },
  { label: "anthropic", value: "anthropic" },
  { label: "gemini", value: "gemini" },
  { label: "ollama", value: "ollama" },
  { label: "openrouter", value: "openrouter" },
  { label: "Imstudio", value: "Imstudio" },
];

const searchForm = ref<ProviderSearchForm>({ display_name: undefined });
const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const providerSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: "供应商展示名称",
    labelWidth: 110,
    key: "display_name",
    type: "input",
    placeholder: "请输入供应商名称",
    clearable: true,
    span: 8,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const { selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<ModelProviderTable>();

const {
  columns,
  columnChecks,
  data,
  loading,
  pagination,
  replaceSearchParams,
  resetSearchParams,
  getData,
  handleSizeChange,
  handleCurrentChange,
  refreshData,
  refreshCreate,
  refreshUpdate,
  refreshRemove,
} = useTable({
  core: {
    apiFn: ModelProviderAPI.listProvider,
    apiParams: {
      page_no: 1,
      page_size: 10,
    },
    columnsFactory: (): ColumnOption<ModelProviderTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: "序号" },
      {
        prop: "provider_id",
        label: "供应商标识",
        minWidth: 150,
        showOverflowTooltip: true,
        formatter: (row: ModelProviderTable) =>
          h(ElTag, { type: "primary" }, () => row.provider_id ?? ""),
      },
      { prop: "display_name", label: "展示名称", minWidth: 150, showOverflowTooltip: true },
      {
        prop: "is_enabled",
        label: "状态",
        width: 88,
        formatter: (row: ModelProviderTable) =>
          h(ElTag, { type: row.is_enabled ? "success" : "info" }, () =>
            row.is_enabled ? "启用" : "停用"
          ),
      },
      {
        prop: "capabilities",
        label: "能力",
        minWidth: 190,
        useSlot: true,
      },
      { prop: "base_url", label: "Base URL", minWidth: 220, showOverflowTooltip: true },
      { prop: "provider_type", label: "适配类型", width: 120, showOverflowTooltip: true },
      { prop: "created_time", label: "创建时间", width: 168, showOverflowTooltip: true },
      { prop: "updated_time", label: "更新时间", width: 168, showOverflowTooltip: true },
      {
        prop: "operation",
        label: "操作",
        width: 240,
        fixed: "right",
        align: "right",
        formatter: (row: ModelProviderTable) => formatProviderOperationCell(row),
      },
    ],
  },
});

const { dialogVisible } = useCrudDialog();
const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const providerFormRenderKey = ref(0);
const detailFormData = ref<ModelProviderTable>({});

const initialFormData: ModelProviderForm = {
  id: undefined,
  provider_id: "",
  display_name: "",
  provider_type: "openai",
  base_url: "",
  api_key_env: undefined,
  api_key: undefined,
  models_endpoint: undefined,
  embedding_base_url: undefined,
  embedding_models_endpoint: undefined,
  rerank_base_url: undefined,
  rerank_models_endpoint: undefined,
  capabilities: ["chat"],
  is_enabled: true,
  headers_json: undefined,
  extra_json: undefined,
};

const formData = ref<ModelProviderForm>({ ...initialFormData });

const rules = reactive({
  provider_id: [{ required: true, message: "请输入供应商标识", trigger: "blur" }],
  display_name: [{ required: true, message: "请输入展示名称", trigger: "blur" }],
  provider_type: [{ required: true, message: "请选择适配类型", trigger: "change" }],
  base_url: [{ required: true, message: "请输入 Base URL", trigger: "blur" }],
  capabilities: [{ required: true, message: "请选择支持能力", trigger: "change" }],
});

const providerDetailItems: import("@/components/others/fa-descriptions/index.vue").DescriptionsItem[] =
  [
    { label: "供应商标识", prop: "provider_id", slot: "provider_id" },
    { label: "展示名称", prop: "display_name" },
    { label: "适配类型", prop: "provider_type" },
    { label: "Base URL", prop: "base_url", span: 2 },
    { label: "模型列表端点", prop: "models_endpoint", span: 2 },
    { label: "Embedding Base URL", prop: "embedding_base_url", span: 2 },
    { label: "Embedding 端点", prop: "embedding_models_endpoint", span: 2 },
    { label: "Rerank Base URL", prop: "rerank_base_url", span: 2 },
    { label: "Rerank 端点", prop: "rerank_models_endpoint", span: 2 },
    { label: "API Key 环境变量", prop: "api_key_env" },
    { label: "支持能力", prop: "capabilities", slot: "capabilities" },
    { label: "状态", prop: "is_enabled", slot: "is_enabled" },
    { label: "额外请求头", prop: "headers_json", slot: "headers_json", span: 2 },
    { label: "扩展配置", prop: "extra_json", slot: "extra_json", span: 2 },
    { label: "创建时间", prop: "created_time" },
    { label: "更新时间", prop: "updated_time" },
  ];

const providerDialogFormItems = computed<FormItem[]>(() => [
  {
    label: "供应商标识",
    key: "provider_id",
    type: "input",
    span: 12,
    props: { placeholder: "如 openai、ollama", maxlength: 100 },
  },
  {
    label: "展示名称",
    key: "display_name",
    type: "input",
    span: 12,
    props: { placeholder: "请输入展示名称", maxlength: 100 },
  },
  {
    label: "适配类型",
    key: "provider_type",
    type: "select",
    span: 12,
    props: { placeholder: "请选择适配类型", options: providerTypeOptions, clearable: false },
  },
  {
    label: "状态",
    key: "is_enabled",
    type: "switch",
    span: 12,
    props: { activeText: "启用", inactiveText: "停用" },
  },
  {
    label: "Base URL",
    key: "base_url",
    type: "input",
    span: 24,
    props: { placeholder: "请输入模型请求基础 URL", maxlength: 500 },
  },
  {
    label: "模型列表端点",
    key: "models_endpoint",
    type: "input",
    span: 24,
    props: { placeholder: "请输入聊天/通用模型列表端点", maxlength: 200 },
  },
  {
    label: "API Key 环境变量",
    key: "api_key_env",
    type: "input",
    span: 12,
    props: { placeholder: "请输入环境变量名", maxlength: 128 },
  },
  {
    label: "API Key",
    key: "api_key",
    type: "input",
    span: 12,
    props: { placeholder: "请输入 API Key", maxlength: 500, showPassword: true },
  },
  {
    label: "支持能力",
    key: "capabilities",
    type: "checkboxgroup",
    span: 24,
    props: { options: capabilityOptions },
  },
  {
    label: "Embedding URL",
    key: "embedding_base_url",
    type: "input",
    span: 12,
    props: { placeholder: "请输入 Embedding Base URL", maxlength: 500 },
  },
  {
    label: "Embedding 端点",
    key: "embedding_models_endpoint",
    type: "input",
    span: 12,
    props: { placeholder: "请输入 Embedding 模型列表端点", maxlength: 200 },
  },
  {
    label: "Rerank URL",
    key: "rerank_base_url",
    type: "input",
    span: 12,
    props: { placeholder: "请输入 Rerank Base URL", maxlength: 200 },
  },
  {
    label: "Rerank 端点",
    key: "rerank_models_endpoint",
    type: "input",
    span: 12,
    props: { placeholder: "请输入 Rerank 模型列表端点", maxlength: 200 },
  },
  {
    label: "额外请求头",
    key: "headers_json",
    type: "input",
    span: 24,
    props: {
      type: "textarea",
      rows: 4,
      placeholder: "请输入 JSON",
    },
  },
  {
    label: "扩展配置",
    key: "extra_json",
    type: "input",
    span: 24,
    props: {
      type: "textarea",
      rows: 4,
      placeholder: "请输入 JSON",
    },
  },
]);

const { submitLoading, handleCloseDialog, handleOpenDialog, handleSubmit } =
  useCrudForm<ModelProviderForm>({
    formData,
    initialFormData,
    dialogVisible,
    dataFormRef,
    formRenderKey: providerFormRenderKey,
    detailApi: ModelProviderAPI.detailProvider,
    createApi: createProvider,
    updateApi: updateProvider,
    titles: { create: "新增模型供应商", update: "修改模型供应商", detail: "模型供应商详情" },
    detailFormData,
    onCreateSuccess: async () => {
      await refreshCreate();
    },
    onUpdateSuccess: async () => {
      await refreshUpdate();
    },
  });

const modelsDrawerVisible = ref(false);
const currentProvider = ref<ModelProviderTable | null>(null);

async function handleSearch(params: ProviderSearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams({
    display_name: params.display_name,
  } as ModelProviderPageQuery);
  void getData();
}

function onResetSearch() {
  searchForm.value = { display_name: undefined };
  void resetSearchParams();
}

function openModelsDrawer(row: ModelProviderTable) {
  currentProvider.value = row;
  modelsDrawerVisible.value = true;
}

async function handleOpenProviderDialog(type: "create" | "update" | "detail", id?: number) {
  await handleOpenDialog(type, id);
  if (type !== "detail") {
    stringifyJsonFormField("headers_json");
    stringifyJsonFormField("extra_json");
  }
}

function buildProviderRowActions(row: ModelProviderTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "models",
      label: "模型",
      artType: "view",
      icon: "ri:apps-2-line",
      iconColor: "var(--el-color-warning)",
      perm: "models_manager:get:list",
      run: () => openModelsDrawer(row),
    },
    {
      key: "detail",
      label: "详情",
      artType: "view",
      perm: "module_model_provider:get:detail",
      run: () => void handleOpenProviderDialog("detail", row.id),
    },
    {
      key: "edit",
      label: "编辑",
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "module_model_provider:put:update",
      run: () => void handleOpenProviderDialog("update", row.id),
    },
    {
      key: "delete",
      label: "删除",
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_model_provider:delete:delete",
      run: () => {
        if (row.id != null) void deleteProviderRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatProviderOperationCell(row: ModelProviderTable) {
  return renderTableOperationCell(buildProviderRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1",
  });
}

async function deleteProviderRow(id: number) {
  try {
    await confirmDelete();
    await ModelProviderAPI.deleteProvider(id);
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  }
}

async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (!ids.length) return;
  try {
    await confirmBatchDelete(ids.length);
    batchDeleting.value = true;
    await Promise.all(ids.map((id) => ModelProviderAPI.deleteProvider(id)));
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  } finally {
    batchDeleting.value = false;
  }
}

function normalizeCapabilities(value: unknown) {
  if (Array.isArray(value)) return value.filter(Boolean);
  if (typeof value !== "string") return [];

  const text = value.trim();
  if (!text) return [];

  try {
    const parsed = JSON.parse(text);
    if (Array.isArray(parsed)) {
      return parsed.filter((item): item is string => typeof item === "string");
    }
  } catch {
    // 兼容后端返回逗号分隔字符串。
  }

  return text
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function stringifyJsonFormField(key: "headers_json" | "extra_json") {
  const formRecord = formData.value as Record<string, unknown>;
  const value = formRecord[key];
  if (value == null || value === "" || typeof value === "string") return;
  formRecord[key] = JSON.stringify(value, null, 2);
}

function parseJsonFormField(
  key: "headers_json" | "extra_json",
  label: string,
  body: ModelProviderForm
) {
  const bodyRecord = body as Record<string, unknown>;
  const value = bodyRecord[key];
  if (value == null || value === "") {
    bodyRecord[key] = undefined;
    return;
  }
  if (typeof value !== "string") return;

  try {
    bodyRecord[key] = JSON.parse(value);
  } catch {
    ElMessage.error(`${label}必须是合法 JSON`);
    throw new Error(`${key} is invalid json`);
  }
}

function normalizeProviderPayload(form: ModelProviderForm) {
  const body = { ...form };
  parseJsonFormField("headers_json", "额外请求头", body);
  parseJsonFormField("extra_json", "扩展配置", body);
  return body;
}

function createProvider(form: ModelProviderForm) {
  return ModelProviderAPI.createProvider(normalizeProviderPayload(form));
}

function updateProvider(id: number, form: ModelProviderForm) {
  return ModelProviderAPI.updateProvider(id, normalizeProviderPayload(form));
}
</script>
