<template>
  <ElDrawer
    v-model="visible"
    :title="drawerTitle"
    size="72%"
    destroy-on-close
    class="models-manager-drawer"
  >
    <div class="fa-full-height models-drawer-content">
      <FaSearchBar
        v-show="showSearchBar"
        ref="searchBarRef"
        v-model="searchForm"
        :items="modelSearchItems"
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
        class="fa-table-card models-table-card"
        :style="{ marginTop: showSearchBar ? '12px' : '0' }"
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
              :perm-create="['models_manager:post:create']"
              :perm-delete="['models_manager:delete:delete']"
              :delete-loading="batchDeleting"
              @add="handleOpenModelDialog('create')"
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
        />
      </ElCard>

      <FaDialog
        v-model="dialogVisible.visible"
        :title="dialogVisible.title"
        width="720px"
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
            :items="modelDetailItems"
            max-height="70vh"
          >
            <template #model_type="{ row }">
              <ElTag type="primary">{{ row?.model_type }}</ElTag>
            </template>
          </FaDescriptions>
        </template>
        <template v-else>
          <FaForm
            :key="modelFormRenderKey"
            ref="dataFormRef"
            v-model="formData"
            scrollbar
            max-height="70vh"
            :items="modelDialogFormItems"
            :rules="rules"
            label-suffix=":"
            :label-width="120"
            label-position="right"
            :span="24"
            :gutter="16"
            :show-reset="false"
            :show-submit="false"
            class="crud-dialog-art-form"
          />
        </template>
      </FaDialog>
    </div>
  </ElDrawer>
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
import ModelProviderAPI, {
  type ModelManagerForm,
  type ModelManagerPageQuery,
  type ModelManagerTable,
  type ModelProviderTable,
} from "@/api/module_ai/model-provider";
import { ElMessage, ElTag } from "element-plus";

const visible = defineModel<boolean>({ default: false });

const props = defineProps<{
  provider: ModelProviderTable;
}>();

const { hasAuth } = useAuth();

type ModelSearchForm = {
  display_name?: string;
};

const providerId = computed(() => props.provider.id ?? props.provider.provider_id ?? "");
const drawerTitle = computed(() => `${props.provider.display_name ?? "模型供应商"} - 模型管理`);

const searchForm = ref<ModelSearchForm>({ display_name: undefined });
const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const modelSearchItems = computed<SearchFormItem[]>(() => [
  {
    label: "模型名称",
    key: "display_name",
    type: "input",
    placeholder: "请输入模型名称",
    clearable: true,
    span: 8,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const { selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<ModelManagerTable>();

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
    apiFn: ModelProviderAPI.listModel,
    apiParams: {
      page_no: 1,
      page_size: 10,
      model_provider_id: providerId.value,
    },
    immediate: false,
    columnsFactory: (): ColumnOption<ModelManagerTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: "序号" },
      { prop: "model_id", label: "模型标识", minWidth: 160, showOverflowTooltip: true },
      { prop: "display_name", label: "展示名称", minWidth: 150, showOverflowTooltip: true },
      {
        prop: "model_type",
        label: "模型类型",
        width: 120,
        formatter: (row: ModelManagerTable) =>
          h(ElTag, { type: "primary" }, () => row.model_type ?? ""),
      },
      { prop: "protocol_override", label: "协议覆盖", minWidth: 130, showOverflowTooltip: true },
      {
        prop: "base_url_override",
        label: "Base URL 覆盖",
        minWidth: 180,
        showOverflowTooltip: true,
      },
      { prop: "dimension", label: "维度", width: 96 },
      { prop: "batch_size", label: "批量大小", width: 100 },
      { prop: "created_time", label: "创建时间", width: 168, showOverflowTooltip: true },
      {
        prop: "operation",
        label: "操作",
        width: 180,
        fixed: "right",
        align: "right",
        formatter: (row: ModelManagerTable) => formatModelOperationCell(row),
      },
    ],
  },
});

watch(
  () => visible.value,
  (open) => {
    if (!open) return;
    replaceSearchParams({
      page_no: 1,
      page_size: pagination.size,
      model_provider_id: providerId.value,
      display_name: searchForm.value.display_name,
    } as ModelManagerPageQuery);
    void getData();
  },
  { immediate: true }
);

const { dialogVisible } = useCrudDialog();
const detailFormData = ref<ModelManagerTable>({});
const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const modelFormRenderKey = ref(0);

const initialFormData: ModelManagerForm = {
  id: undefined,
  model_id: "",
  model_provider_id: providerId.value,
  display_name: "",
  model_type: "chat",
  protocol_override: undefined,
  base_url_override: undefined,
  dimension: undefined,
  batch_size: undefined,
};

const formData = ref<ModelManagerForm>({ ...initialFormData });

const rules = reactive({
  model_id: [{ required: true, message: "请输入模型标识", trigger: "blur" }],
  model_provider_id: [{ required: true, message: "请选择模型供应商", trigger: "blur" }],
  model_type: [{ required: true, message: "请选择模型类型", trigger: "change" }],
});

const modelTypeOptions = [
  { label: "Chat", value: "chat" },
  { label: "Embedding", value: "embedding" },
  { label: "Rerank", value: "rerank" },
];

const modelDetailItems: import("@/components/others/fa-descriptions/index.vue").DescriptionsItem[] =
  [
    { label: "模型标识", prop: "model_id" },
    { label: "供应商ID", prop: "model_provider_id" },
    { label: "展示名称", prop: "display_name" },
    { label: "模型类型", prop: "model_type", slot: "model_type" },
    { label: "协议覆盖", prop: "protocol_override" },
    { label: "Base URL 覆盖", prop: "base_url_override" },
    { label: "维度", prop: "dimension" },
    { label: "批量大小", prop: "batch_size" },
    { label: "创建时间", prop: "created_time" },
    { label: "更新时间", prop: "updated_time" },
  ];

const modelDialogFormItems = computed<FormItem[]>(() => [
  {
    label: "模型标识",
    key: "model_id",
    type: "input",
    span: 24,
    props: { placeholder: "请输入模型稳定标识", maxlength: 100 },
  },
  {
    label: "供应商ID",
    key: "model_provider_id",
    type: "input",
    span: 24,
    props: { disabled: true },
  },
  {
    label: "展示名称",
    key: "display_name",
    type: "input",
    span: 24,
    props: { placeholder: "请输入模型展示名称", maxlength: 100 },
  },
  {
    label: "模型类型",
    key: "model_type",
    type: "select",
    span: 24,
    props: { placeholder: "请选择模型类型", options: modelTypeOptions, clearable: false },
  },
  {
    label: "协议覆盖",
    key: "protocol_override",
    type: "input",
    span: 24,
    props: { placeholder: "请输入协议覆盖", maxlength: 100 },
  },
  {
    label: "Base URL 覆盖",
    key: "base_url_override",
    type: "input",
    span: 24,
    props: { placeholder: "请输入 Base URL 覆盖", maxlength: 100 },
  },
  {
    label: "维度",
    key: "dimension",
    type: "number",
    span: 12,
    props: { min: 1, controlsPosition: "right", style: { width: "100%" } },
  },
  {
    label: "批量大小",
    key: "batch_size",
    type: "number",
    span: 12,
    props: { min: 1, controlsPosition: "right", style: { width: "100%" } },
  },
]);

const { submitLoading, handleCloseDialog, handleOpenDialog, handleSubmit } =
  useCrudForm<ModelManagerForm>({
    formData,
    initialFormData,
    dialogVisible,
    dataFormRef,
    formRenderKey: modelFormRenderKey,
    detailApi: ModelProviderAPI.detailModel,
    createApi: ModelProviderAPI.createModel,
    updateApi: ModelProviderAPI.updateModel,
    titles: { create: "新增模型", update: "修改模型", detail: "模型详情" },
    detailFormData,
    onCreateSuccess: async () => {
      await refreshCreate();
    },
    onUpdateSuccess: async () => {
      await refreshUpdate();
    },
  });

function handleOpenModelDialog(type: "create" | "update" | "detail", id?: number) {
  void handleOpenDialog(type, id, { model_provider_id: providerId.value });
}

async function handleSearch(params: ModelSearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams({
    display_name: params.display_name,
    model_provider_id: providerId.value,
  } as ModelManagerPageQuery);
  void getData();
}

function onResetSearch() {
  searchForm.value = { display_name: undefined };
  void resetSearchParams();
}

function buildModelRowActions(row: ModelManagerTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "detail",
      label: "详情",
      artType: "view",
      perm: "models_manager:get:detail",
      run: () => handleOpenModelDialog("detail", row.id),
    },
    {
      key: "edit",
      label: "编辑",
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "models_manager:put:update",
      run: () => handleOpenModelDialog("update", row.id),
    },
    {
      key: "delete",
      label: "删除",
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "models_manager:delete:delete",
      run: () => {
        if (row.id != null) void deleteModelRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatModelOperationCell(row: ModelManagerTable) {
  return renderTableOperationCell(buildModelRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1",
  });
}

async function deleteModelRow(id: number) {
  try {
    await confirmDelete();
    await ModelProviderAPI.deleteModel(id);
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
    await Promise.all(ids.map((id) => ModelProviderAPI.deleteModel(id)));
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  } finally {
    batchDeleting.value = false;
  }
}
</script>

<style scoped>
:global(.models-manager-drawer .el-drawer__body) {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.models-drawer-content {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  height: 100%;
  flex-direction: column;
}

.models-table-card {
  flex: 1;
  min-height: 0;
}

.models-table-card :deep(.el-card__body) {
  display: flex;
  min-height: 0;
  height: 100%;
  flex-direction: column;
}
</style>
