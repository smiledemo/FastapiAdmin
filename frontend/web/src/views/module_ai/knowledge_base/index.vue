<template>
  <div class="fa-full-height">
    <FaSearchBar
      v-show="showSearchBar"
      ref="searchBarRef"
      v-model="searchForm"
      :items="businessSearchItems"
      :rules="searchBarRules"
      :label-width="100"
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
            :perm-create="['module_knowledge_bases:knowledge_bases:create']"
            :perm-import="['module_knowledge_bases:knowledge_bases:import']"
            :perm-export="['module_knowledge_bases:knowledge_bases:export']"
            :perm-delete="['module_knowledge_bases:knowledge_bases:delete']"
            :delete-loading="batchDeleting"
            :create-loading="createLoading"
            @add="handleAdd"
            @import="openImport"
            @export="openExport"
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
      width="780px"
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
          :items="detailItems"
          label-width="140px"
          max-height="70vh"
          class="knowledge-base-detail"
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
          :label-width="140"
          label-position="right"
          :span="24"
          :gutter="16"
          :show-reset="false"
          :show-submit="false"
          class="crud-dialog-art-form"
        >
          <!-- 分块策略下拉（带描述） -->
          <template #chunk_preset_id="{ modelValue }">
            <ElSelect
              :model-value="modelValue.chunk_preset_id"
              @update:model-value="modelValue.chunk_preset_id = $event"
              placeholder="请选择分块策略"
              clearable
              class="w-full"
            >
              <ElOption
                v-for="p in chunkPresets"
                :key="p.value"
                :label="p.label"
                :value="p.value"
              />
            </ElSelect>
          </template>

          <!-- 嵌入模型下拉：按供应商分组 -->
          <template #embedding_model_spec="{ modelValue }">
            <ElSelect
              :model-value="modelValue.embedding_model_spec"
              @update:model-value="modelValue.embedding_model_spec = $event"
              placeholder="请选择嵌入模型"
              clearable
              filterable
              class="w-full"
            >
              <ElOptionGroup
                v-for="group in embeddingModelGroups"
                :key="group.provider_id"
                :label="group.provider_id"
              >
                <ElOption
                  v-for="m in group.models"
                  :key="`${group.provider_id}:${m.model_id}`"
                  :label="m.display_name || m.model_id"
                  :value="`${group.provider_id}:${m.model_id}`"
                />
              </ElOptionGroup>
            </ElSelect>
          </template>
        </FaForm>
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
      default-template-file-name="knowledge_bases_import_template.xlsx"
      @upload="handleCrudImportUpload"
    />

    <FaExportDialog
      v-model="exportVisible"
      :content-config="exportContentConfig"
      :query-params="exportQueryParams"
      :page-data="data"
      :selection-data="selectedRows"
    />

    <ShareConfigDrawer
      v-if="shareDrawerVisible"
      v-model="shareDrawerVisible"
      :kb-id="currentKbId"
      :kb-name="currentKbName"
    />
  </div>
</template>

<script setup lang="ts">
import { h, computed, ref, reactive, onMounted } from "vue";
import { useRouter } from "vue-router";
import { useAuth } from "@/hooks/core/useAuth";
import { renderTableOperationCell, type TableOperationAction } from "@/utils/table";
import { useTable } from "@/hooks/core/useTable";
import { useImportExport } from "@/hooks/core/useImportExport";
import { useCrudDialog } from "@/hooks/core/useCrudDialog";
import { useTableSelection } from "@/hooks/core/useTableSelection";
import { cleanEmptyArrayParams, stripPaginationParams } from "@/utils/query";
import type { IContentConfig, IObject } from "@/components/modal/types";
import type { AuditSearchFormParams } from "@/components/forms/fa-search-bar/auditSearchFormItems";
import type FaSearchBar from "@/components/forms/fa-search-bar/index.vue";
import type { FormItem } from "@/components/forms/fa-form/index.vue";
import type { ColumnOption } from "@/types/component";
import KnowledgeBaseAPI, {
  type KnowledgeBaseForm,
  type KnowledgeBasePageQuery,
  type KnowledgeBaseTable,
  type ChunkPreset,
} from "@/api/module_knowledge/knowledge_base";
import ModelProviderAPI, { type ModelsGroupItem } from "@/api/module_model_provider/model_provider";
import {
  ElTag,
  ElMessage,
  ElMessageBox,
  ElTooltip,
  ElIcon,
  ElSelect,
  ElOption,
  ElOptionGroup,
} from "element-plus";
import { QuestionFilled } from "@element-plus/icons-vue";
import { ResultEnum } from "@/enums/api/result.enum";
import ShareConfigDrawer from "./components/ShareConfigDrawer.vue";

defineOptions({
  name: "KnowledgeBase",
  inheritAttrs: false,
});

const { hasAuth } = useAuth();
const router = useRouter();

type KnowledgeBaseSearchFormParams = {
  kb_id?: string;
  name?: string;
  kb_type?: string;
  embedding_model_spec?: string;
  llm_model_spec?: string;
  is_published?: string;
} & AuditSearchFormParams;

function normalizeKnowledgeBaseQuery(params: Record<string, unknown>): KnowledgeBasePageQuery {
  const p = { ...params } as Record<string, unknown>;
  if (Array.isArray(p.created_time) && p.created_time.length === 0) p.created_time = undefined;
  if (Array.isArray(p.updated_time) && p.updated_time.length === 0) p.updated_time = undefined;
  return p as unknown as KnowledgeBasePageQuery;
}

const searchForm = ref<KnowledgeBaseSearchFormParams>({
  kb_id: undefined,
  name: undefined,
  kb_type: undefined,
  embedding_model_spec: undefined,
  llm_model_spec: undefined,
  is_published: undefined,
  created_id: undefined,
  updated_id: undefined,
  created_time: [],
  updated_time: [],
});

const showSearchBar = ref(true);
const searchBarRef = ref<InstanceType<typeof FaSearchBar> | null>(null);
const searchBarRules: Record<string, unknown> = {};

const kbTypeOptions = [
  { label: "Milvus", value: "milvus" },
  { label: "Dify", value: "dify" },
  { label: "Notion", value: "notion" },
];

const publishedOptions = [
  { label: "是", value: true },
  { label: "否", value: false },
];

/** 业务搜索项 */
const businessSearchItems = computed(() => [
  {
    label: "知识库名称",
    key: "name",
    type: "input",
    placeholder: "请输入知识库名称",
    clearable: true,
    span: 6,
  },
  {
    label: "知识库类型",
    key: "kb_type",
    type: "select",
    props: { options: kbTypeOptions, placeholder: "请选择知识库类型", clearable: true },
    span: 6,
  },
  {
    label: "是否发布广场",
    key: "is_published",
    type: "select",
    props: { options: publishedOptions, placeholder: "请选择", clearable: true },
    span: 6,
  },
]);

const faTableRef = ref<{ elTableRef?: { clearSelection: () => void } } | null>(null);
const { selectedRows, selectedIds, batchDeleting, onTableSelectionChange } =
  useTableSelection<KnowledgeBaseTable>();
const createLoading = ref(false);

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
    apiFn: KnowledgeBaseAPI.getKnowledgeBaseList,
    apiParams: {
      page_no: 1,
      page_size: 10,
    },
    columnsFactory: (): ColumnOption<KnowledgeBaseTable>[] => [
      { type: "selection", width: 48, fixed: "left" },
      { prop: "kb_id", label: "知识库ID", minWidth: 140, showOverflowTooltip: true },
      { prop: "name", label: "知识库名称", minWidth: 140, showOverflowTooltip: true },
      { prop: "description", label: "描述", minWidth: 160, showOverflowTooltip: true },
      {
        prop: "kb_type",
        label: "类型",
        width: 100,
        formatter: (row: KnowledgeBaseTable) => {
          const opt = kbTypeOptions.find((o) => o.value === row.kb_type);
          return h(ElTag, { type: "primary" }, () => opt?.label ?? row.kb_type ?? "-");
        },
      },
      { prop: "embedding_model_spec", label: "嵌入模型", minWidth: 200, showOverflowTooltip: true },
      {
        prop: "chunk_preset_id",
        label: "分块策略",
        width: 120,
        formatter: (row: KnowledgeBaseTable) => {
          const presetId = (row.additional_params as Record<string, unknown> | undefined)
            ?.chunk_preset_id as string | undefined;
          return presetId ?? "-";
        },
      },
      {
        prop: "is_published",
        label: "发布广场",
        width: 100,
        formatter: (row: KnowledgeBaseTable) =>
          h(ElTag, { type: row.is_published ? "success" : "info" }, () =>
            row.is_published ? "是" : "否"
          ),
      },
      {
        prop: "operation",
        label: "操作",
        width: 300,
        fixed: "right",
        align: "right",
        formatter: (row: KnowledgeBaseTable) => formatOperationCell(row),
      },
    ],
  },
});

/** 供 FaImportDialog / FaExportDialog 的列配置 */
const crudCols = computed(() =>
  columns.value.map((c: ColumnOption<KnowledgeBaseTable>) => {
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
  return normalizeKnowledgeBaseQuery(sp);
});

const importContentConfig = computed<IContentConfig>(() => ({
  permPrefix: "module_knowledge_bases:knowledge_bases",
  cols: crudCols.value,
  indexAction: async () => ({}),
  importTemplate: () => KnowledgeBaseAPI.downloadTemplateKnowledgeBase(),
}));

const exportContentConfig = computed(() => ({
  permPrefix: "module_knowledge_bases:knowledge_bases",
  cols: crudCols.value,
  exportsBlobAction: async (params: IObject) => {
    const merged = normalizeKnowledgeBaseQuery({
      ...(exportQueryParams.value as unknown as Record<string, unknown>),
      ...params,
    } as Record<string, unknown>);
    const res = await KnowledgeBaseAPI.exportKnowledgeBase(merged as KnowledgeBasePageQuery);
    return res.data as Blob;
  },
}));

const { dialogVisible } = useCrudDialog();
const shareDrawerVisible = ref(false);
const currentKbId = ref<number>(0);
const currentKbName = ref("");

const detailFormData = ref<KnowledgeBaseTable>({});

const detailItems: import("@/components/others/fa-descriptions/index.vue").DescriptionsItem[] = [
  { label: "知识库ID", prop: "kb_id" },
  { label: "知识库名称", prop: "name" },
  { label: "描述", prop: "description" },
  { label: "类型", prop: "kb_type" },
  { label: "嵌入模型", prop: "embedding_model_spec" },
  { label: "分块策略", prop: "chunk_preset_id" },
  {
    label: "发布广场",
    prop: "is_published",
    tag: {
      map: {
        true: { text: "是", type: "success" },
        false: { text: "否", type: "info" },
      },
    },
  },
  { label: "创建时间", prop: "created_time" },
  { label: "更新时间", prop: "updated_time" },
  { label: "创建人", prop: "created_by.name" },
  { label: "更新人", prop: "updated_by.name" },
];

const formData = ref<KnowledgeBaseForm & { chunk_preset_id?: string }>({
  kb_id: undefined,
  name: undefined,
  description: undefined,
  kb_type: "milvus",
  embedding_model_spec: undefined,
  llm_model_spec: undefined,
  additional_params: {},
  is_published: false,
  chunk_preset_id: "general",
});

const rules = reactive({
  name: [{ required: true, message: "请填写知识库名称", trigger: "blur" }],
  description: [{ required: true, message: "请填写知识库描述", trigger: "blur" }],
  kb_type: [{ required: true, message: "请选择知识库类型", trigger: "change" }],
  embedding_model_spec: [{ required: true, message: "请选择嵌入模型", trigger: "change" }],
  chunk_preset_id: [{ required: true, message: "请选择分块策略", trigger: "change" }],
});

/** 分块策略列表 */
const chunkPresets = ref<ChunkPreset[]>([]);
/** 嵌入模型分组列表 */
const embeddingModelGroups = ref<ModelsGroupItem[]>([]);

/** 带问号提示的表单项标签 */
function labelWithTooltip(text: string, tip: string) {
  return () =>
    h("span", { style: "display:inline-flex; align-items:center; gap:4px" }, [
      text,
      h(
        ElTooltip,
        { content: tip, placement: "top", effect: "dark" },
        {
          default: () =>
            h(
              ElIcon,
              { style: "cursor: help; color: var(--el-text-color-secondary)" },
              { default: () => h(QuestionFilled) }
            ),
        }
      ),
    ]);
}

const CHUNK_PRESET_TIP =
  "选择文档切分的预设策略，不同策略适用于不同类型文档（如通用、问答、书籍、法规、语义、严格分隔）。";
const EMBEDDING_MODEL_TIP = "选择用于将文档文本向量化的嵌入模型，格式为 供应商标识:模型标识。";

const dialogFormItems = computed<FormItem[]>(() => [
  { key: "name", label: "知识库名称", type: "input", placeholder: "请输入知识库名称" },
  {
    key: "description",
    label: "描述",
    type: "textarea",
    placeholder: "请输入知识库描述",
    props: { rows: 3 },
  },
  {
    key: "kb_type",
    label: "知识库类型",
    type: "select",
    props: { options: kbTypeOptions, placeholder: "请选择知识库类型", clearable: true },
  },
  {
    key: "embedding_model_spec",
    label: labelWithTooltip("嵌入模型", EMBEDDING_MODEL_TIP),
    type: "select",
  },
  {
    key: "chunk_preset_id",
    label: labelWithTooltip("分块策略", CHUNK_PRESET_TIP),
    type: "select",
  },
  {
    key: "is_published",
    label: "发布到广场",
    type: "switch",
    props: { activeText: "是", inactiveText: "否" },
  },
]);

const dataFormRef = ref<{
  resetFields: () => void;
  clearValidate: () => void;
  validate: (cb: (valid: boolean) => void) => void;
} | null>(null);
const submitLoading = ref(false);
const formRenderKey = ref(0);

const { importVisible, exportVisible, openImport, openExport } = useImportExport();

const initialFormData: KnowledgeBaseForm & { chunk_preset_id?: string } = {
  kb_id: undefined,
  name: undefined,
  description: undefined,
  kb_type: "milvus",
  embedding_model_spec: undefined,
  llm_model_spec: undefined,
  additional_params: {},
  is_published: false,
  chunk_preset_id: "general",
};

const handleSearch = async (params: KnowledgeBaseSearchFormParams) => {
  await searchBarRef.value?.validate();
  replaceSearchParams({
    name: params.name,
    kb_type: params.kb_type,
    embedding_model_spec: params.embedding_model_spec,
    llm_model_spec: params.llm_model_spec,
    is_published: params.is_published,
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
    kb_id: undefined,
    name: undefined,
    kb_type: undefined,
    embedding_model_spec: undefined,
    llm_model_spec: undefined,
    is_published: undefined,
    created_id: undefined,
    updated_id: undefined,
    created_time: [],
    updated_time: [],
  };
  await resetSearchParams();
};

function buildRowActions(row: KnowledgeBaseTable): TableOperationAction[] {
  const all: TableOperationAction[] = [
    {
      key: "configure",
      label: "配置",
      artType: "edit",
      icon: "ri:settings-3-line",
      iconColor: "var(--el-color-primary)",
      perm: "module_knowledge_bases:knowledge_bases:query",
      run: () => handleConfigure(row),
    },
    {
      key: "share",
      label: "共享配置",
      artType: "view",
      icon: "ri:share-line",
      iconColor: "var(--el-color-primary)",
      perm: "module_knowledge_share:knowledge_share:query",
      run: () => handleShareConfig(row),
    },
    {
      key: "detail",
      label: "详情",
      artType: "view",
      perm: "module_knowledge_bases:knowledge_bases:query",
      run: () => void openDetailDialog(row),
    },
    {
      key: "edit",
      label: "编辑",
      artType: "edit",
      icon: "ri:edit-2-line",
      perm: "module_knowledge_bases:knowledge_bases:update",
      run: () => void openEditDialog("edit", row),
    },
    {
      key: "delete",
      label: "删除",
      artType: "delete",
      icon: "ri:delete-bin-4-line",
      perm: "module_knowledge_bases:knowledge_bases:delete",
      run: () => deleteRow(row),
    },
  ];
  return all.filter((a) => a.perm != null && hasAuth(a.perm));
}

function handleConfigure(row: KnowledgeBaseTable) {
  if (!row.kb_id) return;
  router.push({ name: "KnowledgeBaseConfigure", params: { kbId: row.kb_id } });
}

function formatOperationCell(row: KnowledgeBaseTable) {
  return renderTableOperationCell(buildRowActions(row), {
    wrapperClass: "inline-flex flex-wrap items-center justify-end gap-1",
  });
}

function handleShareConfig(row: KnowledgeBaseTable) {
  if (row.id == null) return;
  currentKbId.value = row.id;
  currentKbName.value = row.name || row.kb_id || "";
  shareDrawerVisible.value = true;
}

async function openDetailDialog(row: KnowledgeBaseTable) {
  if (!row[PK]) return;
  const response = await KnowledgeBaseAPI.getKnowledgeBaseDetail(row[PK] as number);
  dialogVisible.type = "detail";
  dialogVisible.title = "详情";
  const detail = (response.data.data ?? { ...row }) as KnowledgeBaseTable;
  // 将 additional_params.chunk_preset_id 摊到顶层，便于 Descriptions 读取
  (detail as Record<string, unknown>).chunk_preset_id =
    (detail.additional_params as Record<string, unknown> | undefined)?.chunk_preset_id ?? "-";
  detailFormData.value = detail;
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

async function openEditDialog(type: "add" | "edit", row?: KnowledgeBaseTable) {
  dialogVisible.type = type === "add" ? "create" : "update";
  if (type === "add") {
    dialogVisible.title = "新增知识库";
    Object.assign(formData.value, initialFormData);
    formData.value[PK] = undefined;
    formRenderKey.value += 1;
  } else if (row?.[PK]) {
    dialogVisible.title = "修改知识库";
    formRenderKey.value += 1;
    const response = await KnowledgeBaseAPI.getKnowledgeBaseDetail(row[PK] as number);
    const detail = response.data.data as KnowledgeBaseTable;
    const additional = (detail.additional_params ?? {}) as Record<string, unknown>;
    Object.assign(formData.value, {
      ...initialFormData,
      ...detail,
      additional_params: { ...additional },
      chunk_preset_id: additional.chunk_preset_id ?? "general",
    });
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
    const additional = { ...(formData.value.additional_params ?? {}) } as Record<string, unknown>;
    additional.chunk_preset_id = formData.value.chunk_preset_id || "general";
    const submitData: KnowledgeBaseForm = {
      ...formData.value,
      additional_params: additional,
    };
    // chunk_preset_id 非后端字段，提交前移除
    delete (submitData as Record<string, unknown>).chunk_preset_id;
    const id = formData.value[PK] as number | undefined;
    try {
      submitLoading.value = true;
      if (id) {
        await KnowledgeBaseAPI.updateKnowledgeBase(id, { ...submitData, id });
        await refreshUpdate();
      } else {
        await KnowledgeBaseAPI.createKnowledgeBase(submitData);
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

const deleteRow = async (row: KnowledgeBaseTable) => {
  if (!row[PK]) return;
  try {
    await ElMessageBox.confirm(
      `确定删除知识库「${row.name || row.kb_id}」吗？此操作不可恢复！`,
      "删除确认",
      {
        confirmButtonText: "确定",
        cancelButtonText: "取消",
        type: "warning",
      }
    );
    await KnowledgeBaseAPI.deleteKnowledgeBase([row[PK] as number]);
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
    await KnowledgeBaseAPI.deleteKnowledgeBase(ids);
    ElMessage.success("删除成功");
    faTableRef.value?.elTableRef?.clearSelection();
    await refreshRemove();
  } catch {
    ElMessage.info("已取消删除");
  } finally {
    batchDeleting.value = false;
  }
}

async function handleCrudImportUpload(uploadFormData: FormData) {
  try {
    const res = await KnowledgeBaseAPI.importKnowledgeBase(uploadFormData);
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

async function loadChunkPresets() {
  try {
    const res = await KnowledgeBaseAPI.getChunkPresets();
    chunkPresets.value = res.data.data ?? [];
  } catch (error) {
    console.error("[ChunkPresets]", error);
  }
}

async function loadEmbeddingModels() {
  try {
    const res = await ModelProviderAPI.getModelsGroupByProvider("embedding");
    embeddingModelGroups.value = res.data.data ?? [];
  } catch (error) {
    console.error("[EmbeddingModels]", error);
  }
}

onMounted(async () => {
  await Promise.all([loadChunkPresets(), loadEmbeddingModels()]);
  getData();
});
</script>

<style scoped>
.crud-dialog-art-form :deep(.el-form-item__label) {
  height: auto !important;
  min-height: var(--el-component-custom-height);
  padding-top: 8px;
  line-height: 20px !important;
  white-space: normal;
  overflow-wrap: anywhere;
}

.knowledge-base-detail :deep(.el-descriptions__label) {
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
