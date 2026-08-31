<template>
  <FaDrawer
    v-model="drawerVisible"
    :title="'【' + providerLabel + '】模型信息'"
    direction="rtl"
    :size="drawerSize"
  >
    <div class="drawer-content">
      <FaSearchBar
        v-show="showSearchBar"
        ref="searchBarRef"
        v-model="searchForm"
        :items="modelSearchItems"
        :rules="searchBarRules"
        :is-expand="false"
        :show-expand="true"
        :show-reset="true"
        :show-search="true"
        :disabled-search="false"
        :default-expanded="false"
        @search="handleSearchBarSearch"
        @reset="onResetSearch"
      />

      <ElCard
        class="fa-table-card drawer-table-card"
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
              :perm-create="['models_manager:post:create']"
              :perm-delete="['models_manager:delete:delete']"
              :delete-loading="batchDeleting"
              :create-loading="createLoading"
              @add="handleAdd"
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
          />
        </template>
        <template v-else>
          <FaForm
            :key="formRenderKey"
            scrollbar
            max-height="70vh"
            ref="dataFormRef"
            v-model="formData"
            :items="modelDialogFormItems"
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
    </div>
  </FaDrawer>
</template>

<script setup lang="ts">
import { h } from "vue";
import { useAuth } from "@/hooks/core/useAuth";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTable } from "@/hooks/core/useTable";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { confirmBatchDelete, confirmDelete } from "@/hooks/core/useConfirm";
import { cleanEmptyArrayParams } from "@/utils/query";
import { renderTableOperationCell, type TableOperationAction } from "@/utils/table";
import type { ColumnOption } from "@/types/component";
import type { SearchFormItem } from "@/components/forms/fa-search-bar/index.vue";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type FaForm from "@/components/forms/fa-form/index.vue";
import ModelProviderAPI, {
  type ModelStatusResult,
  type ModelsManagerForm,
  type ModelsManagerPageQuery,
  type ModelsManagerTable,
} from "@/api/module_model_provider/model_provider";
import { useAppStore } from "@stores";
import { DeviceEnum } from "@/enums/settings/device.enum";
import { ElMessage, ElMessageBox, ElTag } from "element-plus";

defineOptions({ name: "ModelProviderModelDrawer", inheritAttrs: false });

const props = defineProps<{
  providerId: string;
  providerLabel: string;
}>();

const drawerVisible = defineModel<boolean>({ required: true });

const appStore = useAppStore();
const { hasAuth } = useAuth();
const drawerSize = computed(() => (appStore.device === DeviceEnum.DESKTOP ? "80%" : "60%"));

type ModelSearchForm = {
  display_name?: string;
  model_id?: string;
  model_type?: string;
};

const modelTypeOptions = [
  { label: "对话（chat）", value: "chat" },
  { label: "向量化（embedding）", value: "embedding" },
  { label: "重排序（rerank）", value: "rerank" },
];

function normalizeModelQuery(params: Record<string, unknown>): ModelsManagerPageQuery {
  return cleanEmptyArrayParams({ ...params }, [
    "created_time",
    "updated_time",
  ]) as unknown as ModelsManagerPageQuery;
}

async function fetchModelsListMerged(params: Record<string, unknown>) {
  const q = normalizeModelQuery({
    page_no: Number(params.current) || Number(params.page_no) || 1,
    page_size: Number(params.size) || Number(params.page_size) || 20,
    display_name: params.display_name,
    model_id: params.model_id,
    model_type: params.model_type,
    model_provider_id: props.providerId,
  });
  return ModelProviderAPI.getModelsManagerList(q);
}

const searchForm = ref<ModelSearchForm>({
  display_name: undefined,
  model_id: undefined,
  model_type: undefined,
});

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
    span: 6,
  },
  {
    label: "模型标识",
    key: "model_id",
    type: "input",
    placeholder: "请输入模型标识",
    clearable: true,
    span: 6,
  },
  {
    label: "模型类型",
    key: "model_type",
    type: "select",
    props: {
      placeholder: "请选择模型类型",
      options: modelTypeOptions,
      clearable: true,
    },
    span: 6,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const { selectedRows, selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<ModelsManagerTable>();

const createLoading = ref(false);
const testingId = ref<number | null>(null);

const {
  columns,
  columnChecks,
  data,
  loading,
  pagination,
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
    apiFn: fetchModelsListMerged,
    apiParams: {
      page_no: 1,
      page_size: 20,
      model_provider_id: props.providerId,
    },
    columnsFactory: (): ColumnOption<ModelsManagerTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { type: "globalIndex", width: 56, label: "序号" },
      { prop: "model_id", label: "模型标识", minWidth: 180, showOverflowTooltip: true },
      { prop: "display_name", label: "模型名称", minWidth: 150, showOverflowTooltip: true },
      {
        prop: "model_type",
        label: "模型类型",
        width: 120,
        formatter: (row: ModelsManagerTable) => {
          const option = modelTypeOptions.find((item) => item.value === row.model_type);
          return h(ElTag, { type: "primary" }, () => option?.label ?? row.model_type ?? "-");
        },
      },
      { prop: "protocol_override", label: "协议覆盖", minWidth: 140, showOverflowTooltip: true },
      {
        prop: "base_url_override",
        label: "Base URL 覆盖",
        minWidth: 180,
        showOverflowTooltip: true,
      },
      { prop: "dimension", label: "维度", width: 100 },
      { prop: "batch_size", label: "Batch Size", width: 120 },
      { prop: "created_time", label: "创建时间", width: 168, showOverflowTooltip: true },
      { prop: "updated_time", label: "更新时间", width: 168, showOverflowTooltip: true },
      {
        prop: "operation",
        label: "操作",
        width: 220,
        fixed: "right",
        align: "right",
        formatter: (row: ModelsManagerTable) => formatModelOperationCell(row),
      },
    ],
  },
});

const { dialogVisible } = useCrudDialog();

const detailFormData = ref<ModelsManagerTable>({});

const modelDetailItems: import("@/components/others/fa-descriptions/index.vue").DescriptionsItem[] =
  [
    { label: "模型标识", prop: "model_id" },
    { label: "供应商标识", prop: "model_provider_id" },
    { label: "模型名称", prop: "display_name" },
    { label: "模型类型", prop: "model_type" },
    { label: "协议覆盖", prop: "protocol_override" },
    { label: "Base URL 覆盖", prop: "base_url_override" },
    { label: "维度", prop: "dimension" },
    { label: "Batch Size", prop: "batch_size" },
    { label: "创建时间", prop: "created_time" },
    { label: "更新时间", prop: "updated_time" },
  ];

const formData = ref<ModelsManagerForm>({
  id: undefined,
  model_id: "",
  model_provider_id: props.providerId,
  display_name: "",
  model_type: "chat",
  protocol_override: undefined,
  base_url_override: undefined,
  dimension: undefined,
  batch_size: undefined,
});

const rules = reactive({
  model_id: [{ required: true, message: "请输入模型标识", trigger: "blur" }],
  model_provider_id: [{ required: true, message: "请选择模型供应商", trigger: "blur" }],
  model_type: [{ required: true, message: "请选择模型类型", trigger: "blur" }],
});

const dataFormRef = ref<InstanceType<typeof FaForm> | null>(null);
const submitLoading = ref(false);
const formRenderKey = ref(0);

const modelDialogFormItems = computed<FormItem[]>(() => [
  {
    label: "供应商标识",
    key: "model_provider_id",
    type: "input",
    span: 24,
    props: { disabled: true },
  },
  {
    label: "模型标识",
    key: "model_id",
    type: "input",
    span: 24,
    props: { placeholder: "请输入模型标识，如 gpt-4.1", maxlength: 100 },
  },
  {
    label: "模型名称",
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
    props: {
      options: modelTypeOptions,
      placeholder: "请选择模型类型",
      clearable: true,
    },
  },
  {
    label: "协议覆盖",
    key: "protocol_override",
    type: "input",
    span: 24,
    props: { placeholder: "可选，覆盖供应商默认协议", maxlength: 100 },
  },
  {
    label: "Base URL 覆盖",
    key: "base_url_override",
    type: "input",
    span: 24,
    props: { placeholder: "可选，覆盖供应商 Base URL", maxlength: 100 },
  },
  {
    label: "维度",
    key: "dimension",
    type: "number",
    span: 24,
    props: { min: 1, controlsPosition: "right", style: { width: "160px" } },
  },
  {
    label: "Batch Size",
    key: "batch_size",
    type: "number",
    span: 24,
    props: { min: 1, controlsPosition: "right", style: { width: "160px" } },
  },
]);

const initialFormData: ModelsManagerForm = {
  id: undefined,
  model_id: "",
  model_provider_id: props.providerId,
  display_name: "",
  model_type: "chat",
  protocol_override: undefined,
  base_url_override: undefined,
  dimension: undefined,
  batch_size: undefined,
};

async function handleSearchBarSearch(params: ModelSearchForm) {
  await searchBarRef.value?.validate?.();
  replaceSearchParams({
    display_name: params.display_name,
    model_id: params.model_id,
    model_type: params.model_type,
    model_provider_id: props.providerId,
  } as Record<string, unknown>);
  getData();
}

function onResetSearch() {
  searchForm.value = {
    display_name: undefined,
    model_id: undefined,
    model_type: undefined,
  };
  void resetSearchParams();
}

async function resetForm() {
  dataFormRef.value?.resetFields();
  dataFormRef.value?.clearValidate();
  Object.assign(formData.value, {
    ...initialFormData,
    model_provider_id: props.providerId,
  });
}

async function handleCloseDialog() {
  dialogVisible.visible = false;
  await resetForm();
}

async function handleAdd() {
  createLoading.value = true;
  try {
    await handleOpenDialog("create");
  } finally {
    createLoading.value = false;
  }
}

async function handleOpenDialog(type: "create" | "update" | "detail", id?: number) {
  dialogVisible.type = type;
  if (id) {
    const response = await ModelProviderAPI.getModelsManagerDetail(id);
    if (type === "detail") {
      dialogVisible.title = "模型详情";
      detailFormData.value = response.data.data ?? {};
    } else {
      dialogVisible.title = "修改模型";
      Object.assign(formData.value, response.data.data);
    }
  } else {
    dialogVisible.title = "新增模型";
    Object.assign(formData.value, {
      ...initialFormData,
      id: undefined,
      model_provider_id: props.providerId,
    });
  }
  formRenderKey.value += 1;
  dialogVisible.visible = true;
}

async function handleSubmit() {
  dataFormRef.value?.validate(async (valid: boolean) => {
    if (!valid) return;
    const id = formData.value.id;
    try {
      submitLoading.value = true;
      if (id) {
        await ModelProviderAPI.updateModelsManager(id, { id, ...formData.value });
        await refreshUpdate();
      } else {
        await ModelProviderAPI.createModelsManager({
          ...formData.value,
          model_provider_id: props.providerId,
        });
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

function buildModelRowActions(row: ModelsManagerTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "test",
      label: "测试",
      artType: "view",
      icon: "ri:pulse-line",
      iconColor: "var(--el-color-primary)",
      perm: "model_managet:get:models_status",
      disabled: testingId.value === row.id,
      run: () => handleTestModel(row),
    },
    {
      key: "detail",
      label: "详情",
      artType: "view",
      perm: "models_manager:get:detail",
      run: () => void handleOpenDialog("detail", row.id),
    },
    {
      key: "edit",
      label: "编辑",
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "models_manager:put:update",
      run: () => void handleOpenDialog("update", row.id),
    },
    {
      key: "delete",
      label: "删除",
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "models_manager:delete:delete",
      run: () => {
        if (row.id != null) deleteModelRow(row.id);
      },
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function formatModelOperationCell(row: ModelsManagerTable) {
  return renderTableOperationCell(buildModelRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1 model-drawer-actions",
  });
}

async function handleTestModel(row: ModelsManagerTable) {
  if (!row.model_provider_id || !row.model_id) {
    ElMessage.warning("模型供应商标识或模型标识缺失，无法测试");
    return;
  }
  if (testingId.value === row.id) return;
  testingId.value = row.id ?? null;
  const spec = `${row.model_provider_id}:${row.model_id}`;
  try {
    const res = await ModelProviderAPI.getModelsStatus(spec);
    const result: ModelStatusResult = res.data.data;
    const ok = result?.status === "available";
    const typeLabel =
      { chat: "对话", embedding: "向量化", rerank: "重排序" }[result?.model_type] ??
      result?.model_type ??
      "未知";
    ElMessageBox.alert(
      `状态：${ok ? "正常" : "异常"}\n类型：${typeLabel}\n信息：${result?.message ?? "无"}`,
      "模型测试结果",
      { confirmButtonText: "确定", type: ok ? "success" : "error" }
    );
  } catch (error: unknown) {
    console.error("[TestModel]", error);
  } finally {
    testingId.value = null;
  }
}

async function deleteModelRow(id: number) {
  try {
    await confirmDelete();
    await ModelProviderAPI.deleteModelsManager([id]);
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  }
}

async function handleBatchDelete() {
  const ids = selectedIds.value;
  if (ids.length === 0) {
    ElMessage.warning("请先选择要删除的数据");
    return;
  }
  try {
    await confirmBatchDelete(ids.length);
    batchDeleting.value = true;
    await ModelProviderAPI.deleteModelsManager(ids);
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    // 用户取消
  } finally {
    batchDeleting.value = false;
  }
}
</script>

<style lang="scss" scoped>
.drawer-content {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.drawer-table-card {
  flex: 1;
  min-height: 0;
}
</style>
