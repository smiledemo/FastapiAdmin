<template>
  <div class="archive-panel">
    <p v-if="detailTargetFailed" role="alert">档案版本无法打开，请核对当前权限或版本状态。</p>
    <p v-if="loadFailed" role="alert">
      档案采集配置加载失败。<ElButton link @click="initialize">重新加载</ElButton>
    </p>
    <section v-if="options && (options.can_create || options.can_manage_catalog)">
      <div v-if="options.can_manage_catalog" class="actions">
        <ElButton @click="createCatalog('directories')">新增目录</ElButton>
        <ElButton @click="createCatalog('categories')">新增分类</ElButton>
      </div>
      <template v-if="options.can_create">
        <h3>采集信息</h3>
        <p v-if="!directories.length || !categories.length">
          开始采集前，请由医院管理员配置档案目录和分类。
        </p>
        <ElForm label-position="top" :disabled="fieldsLocked" class="metadata">
          <ElFormItem label="目录">
            <ElSelect v-model="fields.directory_id" filterable placeholder="选择目录">
              <ElOption
                v-for="item in directories"
                :key="item.id"
                :label="item.name + ' · ' + item.code"
                :value="item.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="分类">
            <ElSelect v-model="fields.category_id" filterable placeholder="选择分类">
              <ElOption
                v-for="item in categories"
                :key="item.id"
                :label="item.name + ' · ' + item.code"
                :value="item.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="归属科室">
            <ElSelect v-model="fields.owner_dept_id" filterable placeholder="选择归属科室">
              <ElOption
                v-for="item in options.departments"
                :key="item.id"
                :label="item.name"
                :value="item.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="院区">
            <ElSelect
              v-model="fields.campus_ids"
              multiple
              filterable
              collapse-tags
              placeholder="选择院区"
            >
              <ElOption
                v-for="item in options.campuses"
                :key="item.id"
                :label="item.name"
                :value="item.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="密级">
            <ElSelect v-model="fields.classification">
              <ElOption
                v-for="(level, index) in classifications.slice(0, options.max_classification + 1)"
                :key="level"
                :label="level"
                :value="index"
              />
            </ElSelect>
          </ElFormItem>
        </ElForm>
        <ElTabs v-model="mode" :before-leave="canSwitch">
          <ElTabPane label="文件导入" name="files">
            <div class="actions">
              <ElButton :disabled="busy" @click="picker?.click()">选择文件</ElButton>
              <ElButton :disabled="busy" @click="folder?.click()">导入文件夹</ElButton>
              <input ref="picker" type="file" multiple hidden @change="addFiles" />
              <input ref="folder" type="file" webkitdirectory multiple hidden @change="addFiles" />
              <ElButton
                type="primary"
                :loading="busy"
                :disabled="!ready || !pending"
                @click="uploadFiles"
                >上传待处理文件</ElButton
              >
              <ElButton v-if="files.length" :disabled="busy" @click="files = []">清空列表</ElButton>
            </div>
            <p class="hint">每个文件建立一份档案，标题取自文件名。同一批次共享上面的采集信息。</p>
            <ul v-if="files.length" class="file-list">
              <li v-for="row in files" :key="row.job.key">
                <span>{{ row.file.webkitRelativePath || row.file.name }}</span>
                <span role="status">{{ row.status }}</span>
                <ElButton
                  link
                  :disabled="busy"
                  @click="files = files.filter((item) => item !== row)"
                  >移除</ElButton
                >
              </li>
            </ul>
          </ElTabPane>
          <ElTabPane label="手机扫描" name="scan">
            <ElForm label-position="top">
              <ElFormItem label="扫描档案标题">
                <ElInput
                  v-model="scanTitle"
                  :disabled="
                    busy || scanAttempted || scanRestoring || scanPreparing || scanConflict
                  "
                  maxlength="150"
                  placeholder="输入扫描档案标题"
                />
              </ElFormItem>
            </ElForm>
            <ArchiveScanner
              ref="scanner"
              v-model="pages"
              :locked="busy || scanLocked || scanRestoring || scanPreparing || scanConflict"
              :max-page-count="options.max_scan_pages"
              :max-file-bytes="options.max_file_bytes"
              :max-scan-bytes="options.max_scan_bytes"
              @empty="eraseScan"
            />
            <div class="actions scan-submit">
              <ElButton
                type="primary"
                :loading="busy"
                :disabled="
                  !ready ||
                  !pages.length ||
                  !scanTitle.trim() ||
                  !online ||
                  scanRestoring ||
                  scanPreparing ||
                  scanConflict
                "
                @click="uploadScan"
                >{{ scanLocked ? "继续扫描上传" : "合并 PDF 并上传" }}</ElButton
              >
              <ElButton v-if="pages.length" :disabled="busy" @click="resetScan">清空扫描</ElButton>
              <ElButton
                v-if="offlineSupported"
                :loading="scanPreparing"
                :disabled="
                  !vaultReady || !online || busy || scanRestoring || scanAttempted || scanConflict
                "
                @click="openOfflineScanner"
                >准备并打开离线扫描</ElButton
              >
              <span role="status">{{ scanProgress }}</span>
            </div>
            <p v-if="!online" class="hint">网络已断开，连接恢复后可继续上传。</p>
            <p v-if="pages.length && !busy" role="status">未同步 · {{ scanCacheStatus }}</p>
            <p v-else-if="scanRestoring" role="status">正在恢复本地扫描草稿。</p>
            <div v-if="scanConflict" class="actions">
              <ElButton v-if="!serverConflict" link type="primary" @click="restoreScanDraft"
                >重新加载已保存的草稿</ElButton
              >
              <ElButton
                v-if="serverConflict && scanJob.draft"
                link
                @click="openDetail(scanJob.draft.id)"
                >核对原档案</ElButton
              >
              <ElButton v-if="serverConflict" link :disabled="!online" @click="retryScanConflict"
                >重试原任务</ElButton
              >
              <ElButton link @click="forkScan">保留照片另建草稿</ElButton>
            </div>
            <p v-if="!offlineSupported" class="hint">
              离线重开需要支持安全存储和 Service Worker 的浏览器。
            </p>
          </ElTabPane>
        </ElTabs>
      </template>
    </section>

    <section>
      <div class="actions">
        <h3>档案版本</h3>
        <ElButton type="primary" plain @click="searchOpen = true">档案检索</ElButton>
        <ElButton :loading="listLoading" @click="loadList(0)">刷新</ElButton>
        <ElButton @click="custodyQueueOpen = true">借阅移交与复核</ElButton>
        <ElButton v-if="options?.can_dispose" @click="openDisposition()">处置清单</ElButton>
        <ElButton @click="workItemsOpen = true">任务与消息</ElButton>
        <ElButton @click="openExemptionInbox()">无水印审批</ElButton>
      </div>
      <ElTable :data="versions" v-loading="listLoading" empty-text="当前没有可查看的档案版本">
        <ElTableColumn prop="title" label="档案名称" min-width="150" />
        <ElTableColumn prop="version_no" label="版本" width="60" />
        <ElTableColumn label="流程" min-width="135">
          <template #default="{ row }">
            {{ workflowLabels[row.workflow_state as WorkflowState]
            }}{{ row.is_current ? " · 当前正式版" : "" }}
          </template>
        </ElTableColumn>
        <ElTableColumn label="原件" min-width="95">
          <template #default="{ row }">{{ row.original ? "已登记" : "待上传" }}</template>
        </ElTableColumn>
        <ElTableColumn label="操作" width="72">
          <template #default="{ row }"
            ><ElButton link type="primary" @click="openDetail(row.id)">详情</ElButton></template
          >
        </ElTableColumn>
      </ElTable>
      <div class="actions pagination">
        <ElButton :disabled="offset === 0 || listLoading" @click="loadList(offset - 50)"
          >上一页</ElButton
        >
        <ElButton :disabled="versions.length < 50 || listLoading" @click="loadList(offset + 50)"
          >下一页</ElButton
        >
      </div>
    </section>

    <ElDialog v-model="detailOpen" title="档案版本详情" width="min(92vw, 660px)" destroy-on-close>
      <dl v-if="detail" class="detail">
        <dt>档案名称</dt>
        <dd>{{ detail.title }}</dd>
        <dt>档案编号</dt>
        <dd>{{ detail.archive_id }}（第 {{ detail.version_no }} 版）</dd>
        <dt>资源编号</dt>
        <dd>{{ detail.resource_id }}</dd>
        <dt>目录 / 分类</dt>
        <dd>
          {{ displayName(directories, detail.directory_id) }} /
          {{ displayName(categories, detail.category_id) }}
        </dd>
        <dt>归属科室</dt>
        <dd>{{ detail.organisation_snapshot.department.name }}</dd>
        <dt>院区</dt>
        <dd>
          {{ detail.organisation_snapshot.campuses.map((campus) => campus.name).join("、") || "—" }}
        </dd>
        <dt>密级</dt>
        <dd>{{ classifications[detail.classification] }}</dd>
        <dt>档号</dt>
        <dd>{{ detail.document_number || "—" }}</dd>
        <dt>形成日期</dt>
        <dd>{{ detail.formed_on || "—" }}</dd>
        <dt>有效期</dt>
        <dd>{{ detail.valid_from || "—" }} 至 {{ detail.valid_until || "—" }}</dd>
        <dt>保管期限</dt>
        <dd>
          {{
            detail.retention_permanent
              ? "永久"
              : detail.retention_years
                ? detail.retention_years + " 年"
                : "—"
          }}
        </dd>
        <dt>版本登记的纸质位置</dt>
        <dd>{{ detail.paper_location || "—" }}</dd>
        <dt>原件</dt>
        <dd>
          {{
            detail.original
              ? detail.original.media_type +
                " · " +
                detail.original.byte_size.toLocaleString() +
                " 字节"
              : "待上传"
          }}
        </dd>
        <template v-if="detail.original?.scan_page_count">
          <dt>扫描原图</dt>
          <dd>已保留 {{ detail.original.scan_page_count }} 页</dd>
        </template>
        <template v-if="detail.original"
          ><dt>SHA-256</dt>
          <dd>{{ detail.original.sha256 }}</dd></template
        >
      </dl>
      <details v-if="detail?.original?.scan_acquisition?.length" class="acquisition">
        <summary>扫描采集时间</summary>
        <dl v-for="page in detail.original.scan_acquisition" :key="page.position" class="detail">
          <dt>扫描原图</dt>
          <dd>
            第 {{ page.position }} 张<span v-if="page.pdf_pages">
              · PDF 第 {{ page.pdf_pages.join("、") }} 页</span
            >
          </dd>
          <dt>拍摄时间（EXIF）</dt>
          <dd>{{ page.captured_at || "未记录" }}</dd>
          <dt>设备选入时间</dt>
          <dd>{{ localTime(page.device_at) }}</dd>
          <dt>服务器收齐时间</dt>
          <dd>{{ localTime(page.server_received_at) }}</dd>
        </dl>
      </details>
      <div v-if="detail" class="actions scan-submit">
        <ElButton
          v-if="['published', 'archived'].includes(detail.workflow_state)"
          @click="showCustody()"
          >借阅与移交</ElButton
        >
        <ElButton v-if="detail.can_dispose" @click="openDisposition(detail.id)">档案处置</ElButton>
        <ElButton @click="evidenceOpen = true">证据引用</ElButton>
        <ElButton
          v-if="detail.original && (detail.can_preview || detail.can_download)"
          @click="openDelivery()"
          >预览与下载</ElButton
        >
        <ElButton v-if="detail.original && detail.can_proofread" @click="proofreadOpen = true"
          >识别与校对</ElButton
        >
        <ElButton
          v-if="
            detail.can_append &&
            options &&
            ['published', 'archived'].includes(detail.workflow_state)
          "
          @click="nextOpen = true"
          >新增版本</ElButton
        >
      </div>
      <ArchiveIndexStatus
        v-if="detailOpen && detail && ['published', 'archived'].includes(detail.workflow_state)"
        :key="detail.id"
        :version-id="detail.id"
      />
      <ArchiveWorkflow
        v-if="detailOpen && detail"
        :key="`workflow-${detail.id}-${focusedApprovalId ?? 0}`"
        :version-id="detail.id"
        :approval-id="focusedApprovalId"
        @change="workflowChanged"
      />
    </ElDialog>
    <ElDialog v-model="searchOpen" title="档案检索" width="min(94vw, 920px)" destroy-on-close>
      <ArchiveSearch v-if="searchOpen" @open="openSearchArchive" />
    </ElDialog>
    <ElDialog
      v-model="custodyOpen"
      title="档案借阅与移交"
      width="min(94vw, 760px)"
      append-to-body
      destroy-on-close
    >
      <ArchiveCustody
        v-if="custodyOpen && detail"
        :key="detail.id"
        :version-id="detail.id"
        :record-id="custodyRecordId"
      />
    </ElDialog>
    <ElDialog
      v-model="custodyQueueOpen"
      title="借阅移交与到期复核"
      width="min(94vw, 760px)"
      destroy-on-close
    >
      <ArchiveCustody v-if="custodyQueueOpen" @open="openCustodyRecord" />
    </ElDialog>
    <ElDialog
      v-model="dispositionOpen"
      title="档案处置清单"
      width="min(94vw, 800px)"
      append-to-body
      destroy-on-close
    >
      <ArchiveDisposition
        v-if="dispositionOpen"
        :version-id="dispositionVersionId"
        :can-export="options?.can_export_disposition"
        @changed="onDispositionChanged"
      />
    </ElDialog>
    <ElDialog
      v-model="evidenceOpen"
      title="档案证据引用"
      width="min(94vw, 850px)"
      append-to-body
      destroy-on-close
    >
      <ArchiveEvidence
        v-if="evidenceOpen && detail"
        :key="detail.id"
        :target-id="detail.id"
        @open="openEvidenceSource"
      />
    </ElDialog>
    <ElDialog
      v-model="deliveryOpen"
      title="预览与下载"
      width="min(94vw, 720px)"
      append-to-body
      destroy-on-close
    >
      <ArchiveDelivery
        v-if="deliveryOpen && detail"
        :key="detail.id"
        :resource-id="detail.resource_id"
        :exemption-id="deliveryRecordId"
        :can-preview="!!detail.can_preview"
        :can-download="!!detail.can_download"
      />
    </ElDialog>
    <ElDialog
      v-model="exemptionInboxOpen"
      title="无水印审批"
      width="min(94vw, 720px)"
      destroy-on-close
    >
      <ArchiveExemptionInbox
        v-if="exemptionInboxOpen"
        :exemption-id="exemptionRecordId"
        @open="openExemptionArchive"
      />
    </ElDialog>
    <ElDialog
      v-model="workItemsOpen"
      title="档案任务与消息"
      width="min(92vw, 660px)"
      destroy-on-close
    >
      <ArchiveWorkItems v-if="workItemsOpen" @open="openWorkItem" />
    </ElDialog>
    <ElDialog
      v-model="nextOpen"
      title="新增档案版本"
      width="min(92vw, 620px)"
      :before-close="closeNextVersion"
      append-to-body
      destroy-on-close
    >
      <ArchiveNextVersion
        v-if="nextOpen && detail && options"
        ref="nextVersion"
        :key="detail.id"
        :source="detail"
        :file-limit="options.max_file_bytes"
        @created="versionCreated"
      />
    </ElDialog>
    <ElDialog
      v-model="proofreadOpen"
      title="档案识别与校对"
      width="min(94vw, 900px)"
      :before-close="closeProofread"
      destroy-on-close
      append-to-body
    >
      <ArchiveProofread
        v-if="detail && proofreadOpen"
        ref="proofread"
        :key="detail.resource_id"
        :resource-id="detail.resource_id"
      />
    </ElDialog>
    <ElDialog
      v-model="catalogOpen"
      :title="catalogType === 'directories' ? '新增目录' : '新增分类'"
      width="min(92vw, 440px)"
    >
      <ElForm label-position="top" @submit.prevent="saveCatalog">
        <ElFormItem label="编码"><ElInput v-model="catalogForm.code" maxlength="48" /></ElFormItem>
        <ElFormItem label="名称"><ElInput v-model="catalogForm.name" maxlength="64" /></ElFormItem>
        <ElFormItem v-if="catalogType === 'directories'" label="上级目录">
          <ElSelect v-model="catalogForm.parent_id" placeholder="根级目录" clearable filterable>
            <ElOption
              v-for="item in directories"
              :key="item.id"
              :value="item.id"
              :label="item.name + ' · ' + item.code"
            />
          </ElSelect>
        </ElFormItem>
        <ElButton
          native-type="submit"
          type="primary"
          :loading="catalogSaving"
          :disabled="!catalogForm.code.trim() || !catalogForm.name.trim()"
          >保存</ElButton
        >
      </ElForm>
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import {
  computed,
  defineAsyncComponent,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Auth } from "@utils";
import {
  openScanVault,
  scanClearedEvent,
  scanSessionId,
  ScanVaultConflict,
  type ScanVault,
} from "@/utils/scan-vault";
import ArchiveScanner from "./scanner.vue";
import { recordScanPages, restoreScanPages, type SavedScan, type OfflineScan } from "./scan-draft";
import { workflowLabels, type WorkflowState } from "./workflow";
import type { WorkTarget } from "./work-target";
import {
  api,
  formatMiB,
  importFile,
  intakeStatus,
  newJob,
  newKey,
  submitScan,
  type DraftFields,
  type IntakeJob,
  type ScanPage,
} from "./intake";

const ArchiveProofread = defineAsyncComponent(() => import("./proofread.vue"));
const props = defineProps<{
  selectedVersion?: { id: number };
  scanTarget?: number;
  workTarget?: number;
}>();
const ArchiveCustody = defineAsyncComponent(() => import("./custody.vue"));
const ArchiveDisposition = defineAsyncComponent(() => import("./disposition.vue"));
const ArchiveEvidence = defineAsyncComponent(() => import("./evidence-references.vue"));
const ArchiveSearch = defineAsyncComponent(() => import("./search.vue"));
const ArchiveIndexStatus = defineAsyncComponent(() => import("./index-status.vue"));
const ArchiveDelivery = defineAsyncComponent(() => import("./delivery.vue"));
const ArchiveExemptionInbox = defineAsyncComponent(() => import("./exemption-inbox.vue"));
const ArchiveWorkflow = defineAsyncComponent(() => import("./workflow.vue"));
const ArchiveWorkItems = defineAsyncComponent(() => import("./work-items.vue"));
const ArchiveNextVersion = defineAsyncComponent(() => import("./next-version.vue"));
type Named = { id: number; name: string; code: string };
type Options = {
  can_create: boolean;
  can_manage_catalog: boolean;
  can_dispose?: boolean;
  can_export_disposition?: boolean;
  can_read_catalog: boolean;
  max_classification: number;
  max_file_bytes: number;
  max_scan_bytes: number;
  max_scan_pages: number;
  departments: Named[];
  campuses: Named[];
};
type Version = {
  id: number;
  archive_id: number;
  version_no: number;
  resource_id: number;
  title: string;
  can_proofread?: boolean;
  can_preview?: boolean;
  can_download?: boolean;
  can_append?: boolean;
  can_dispose?: boolean;
  workflow_state: WorkflowState;
  is_current: boolean;
  directory_id: number;
  category_id: number;
  classification: number;
  owner_dept_id: number;
  campus_ids: number[];
  responsible_user_id?: number;
  organisation_snapshot: { department: Named; campuses: Named[] };
  document_number?: string;
  formed_on?: string;
  valid_from?: string;
  valid_until?: string;
  retention_years?: number;
  retention_permanent: boolean;
  paper_location?: string;
  original?: {
    media_type: string;
    byte_size: number;
    sha256: string;
    scan_page_count?: number;
    scan_acquisition?: {
      position: number;
      captured_at?: string;
      device_at?: string;
      server_received_at?: string;
      pdf_pages?: number[];
    }[];
  };
};
type CatalogType = "directories" | "categories";
type FileRow = { file: File; title: string; job: IntakeJob; status: string };

const options = ref<Options>();
const loadFailed = ref(false);
const directories = ref<Named[]>([]);
const categories = ref<Named[]>([]);
const versions = ref<Version[]>([]);
const detail = ref<Version>();
const detailOpen = ref(false);
const searchOpen = ref(false);
const custodyOpen = ref(false);
const custodyQueueOpen = ref(false);
const dispositionOpen = ref(false);
const dispositionVersionId = ref<number>();
const evidenceOpen = ref(false);
const deliveryOpen = ref(false);
const exemptionInboxOpen = ref(false);
const workItemsOpen = ref(false);
const focusedApprovalId = ref<number>();
const deliveryRecordId = ref<number>();
const custodyRecordId = ref<number>();
const exemptionRecordId = ref<number>();
const nextOpen = ref(false);
const nextVersion = ref<InstanceType<typeof ArchiveNextVersion>>();
const proofreadOpen = ref(false);
const proofread = ref<InstanceType<typeof ArchiveProofread>>();
const catalogOpen = ref(false);

async function closeProofread(done: () => void) {
  if (!proofread.value || (await proofread.value.canClose())) done();
}
const catalogSaving = ref(false);
const catalogType = ref<CatalogType>("directories");
const catalogForm = ref({ code: "", name: "", parent_id: undefined as number | undefined });
const offset = ref(0);
const listLoading = ref(false);
const busy = ref(false);
const mode = ref(window.matchMedia("(pointer: coarse)").matches ? "scan" : "files");
const classifications = ["普通", "内部", "高敏感"];
const fields = reactive<DraftFields>({ campus_ids: [], classification: 1 });
const ready = computed(() =>
  Boolean(fields.directory_id && fields.category_id && fields.owner_dept_id)
);
const picker = ref<HTMLInputElement>();
const folder = ref<HTMLInputElement>();
const files = ref<FileRow[]>([]);
const pages = ref<ScanPage[]>([]);
const scanner = ref<InstanceType<typeof ArchiveScanner>>();
const scanTitle = ref("");
const scanJob = ref(newJob());
const scanAttempted = ref(false);
const scanLocked = ref(false);
const scanProgress = ref("");
const online = ref(navigator.onLine);
const scanRestoring = ref(false);
const scanConflict = ref(false);
const serverConflict = ref(false);
const scanPreparing = ref(false);
const vaultReady = ref(false);
const offlineSupported =
  window.isSecureContext &&
  "serviceWorker" in navigator &&
  !!globalThis.crypto?.subtle &&
  !!globalThis.indexedDB;
const scanCacheStatus = ref("正在加密暂存");
const localTime = (time?: string) => (time ? new Date(time).toLocaleString() : "未记录");

let vault: ScanVault<SavedScan> | undefined;
let offline: OfflineScan | undefined;
let persistChain = Promise.resolve(true);
let saveTimer: ReturnType<typeof setTimeout> | undefined;
let expireTimer: ReturnType<typeof setTimeout> | undefined;
let scanExpiry = 0;
let uploadController: AbortController | undefined;
let disposed = false;
let recoveryInitialized = false;
let sessionGeneration = 0;
const pending = computed(() => files.value.some((row) => !row.job.done));
const fieldsLocked = computed(
  () =>
    busy.value ||
    scanPreparing.value ||
    scanRestoring.value ||
    scanAttempted.value ||
    files.value.some((row) => !row.job.done && row.status !== "待上传")
);

function canSwitch() {
  return !busy.value;
}

async function loadCatalog(path: CatalogType) {
  const rows: Named[] = [];
  for (let start = 0; ; start += 50) {
    const page = await api<Named[]>("/archives/" + path, { params: { offset: start } });
    rows.push(...page);
    if (page.length < 50) return rows;
  }
}

async function reloadCatalog() {
  [directories.value, categories.value] = await Promise.all([
    loadCatalog("directories"),
    loadCatalog("categories"),
  ]);
}

async function initialize() {
  if (!recoveryInitialized) scanRestoring.value = true;
  loadFailed.value = false;
  try {
    const value = await api<Options>("/archives/intake-options");
    if (value.can_read_catalog) await reloadCatalog();
    if (!scanAttempted.value)
      fields.classification = Math.min(fields.classification, value.max_classification);
    const [department] = value.departments;
    if (department && value.departments.length === 1 && !fields.owner_dept_id)
      fields.owner_dept_id = department.id;
    options.value = value;
    if (!recoveryInitialized && !disposed) {
      recoveryInitialized = true;
      await restoreScanDraft();
    }
  } catch {
    loadFailed.value = true;
  } finally {
    scanRestoring.value = false;
  }
}

async function loadList(start: number) {
  listLoading.value = true;
  try {
    versions.value = await api<Version[]>("/archives", { params: { offset: start } });
    offset.value = start;
  } catch {
    // The shared request client displays the error.
  } finally {
    listLoading.value = false;
  }
}

let detailRequest = 0;
const detailTargetFailed = ref(false);
async function openDetail(id: number, target?: WorkTarget) {
  const current = ++detailRequest;
  detailOpen.value = false;
  detail.value = undefined;
  detailTargetFailed.value = false;
  try {
    const result = await api<Version>("/archive-versions/" + id);
    if (current !== detailRequest) return;
    detail.value = result;
    focusedApprovalId.value = target?.kind === "archive_approval" ? target.recordId : undefined;
    detailOpen.value = true;
    if (target?.kind === "custody") showCustody(target.recordId);
    if (target?.kind === "archive_delivery" && detail.value.can_download)
      openDelivery(target.recordId);
  } catch {
    if (current === detailRequest) detailTargetFailed.value = true;
  }
}

function openDelivery(exemptionId?: number) {
  deliveryRecordId.value = exemptionId;
  deliveryOpen.value = true;
}

function showCustody(recordId?: number) {
  custodyRecordId.value = recordId;
  custodyOpen.value = true;
}

function openDisposition(versionId?: number) {
  dispositionVersionId.value = versionId;
  dispositionOpen.value = true;
}

function onDispositionChanged(withdrawnVersionId?: number) {
  if (withdrawnVersionId && detail.value?.id === withdrawnVersionId) detailOpen.value = false;
  void loadList(offset.value);
}

function openExemptionInbox(exemptionId?: number) {
  exemptionRecordId.value = exemptionId;
  exemptionInboxOpen.value = true;
}

function openWorkItem(target: WorkTarget) {
  workItemsOpen.value = false;
  if (target.kind === "watermark_exemption") {
    openExemptionInbox(target.recordId);
  } else if (target.kind === "archive_disposition") {
    openDisposition(target.versionId);
  } else if (target.withdrawn && target.kind === "custody") {
    custodyQueueOpen.value = true;
  } else {
    void openDetail(target.versionId, target);
  }
}

function openExemptionArchive(id: number) {
  exemptionInboxOpen.value = false;
  void openDetail(id);
}

function openCustodyRecord(id: number) {
  custodyQueueOpen.value = false;
  void openDetail(id, { kind: "custody", versionId: id });
}

function openEvidenceSource(id: number) {
  evidenceOpen.value = false;
  void openDetail(id);
}

function openSearchArchive(id: number) {
  searchOpen.value = false;
  void openDetail(id);
}

function workflowChanged(result: { state: WorkflowState }) {
  if (result.state === "voided") {
    detailOpen.value = false;
    detail.value = undefined;
  } else if (detail.value) {
    void openDetail(detail.value.id);
  }
  void loadList(offset.value);
}

async function closeNextVersion(done: () => void) {
  if (!nextVersion.value || (await nextVersion.value.canClose())) done();
}

function versionCreated(id: number) {
  nextOpen.value = false;
  void openDetail(id);
  void loadList(0);
}

function displayName(entries: Named[], id: number) {
  return entries.find((item) => item.id === id)?.name || "#" + id;
}

function createCatalog(type: CatalogType) {
  catalogType.value = type;
  catalogForm.value = { code: "", name: "", parent_id: undefined };
  catalogOpen.value = true;
}

async function saveCatalog() {
  if (catalogSaving.value) return;
  catalogSaving.value = true;
  try {
    await api("/archives/" + catalogType.value, { method: "post", data: catalogForm.value });
    catalogOpen.value = false;
    await reloadCatalog();
  } catch {
    // The shared request client displays the error.
  } finally {
    catalogSaving.value = false;
  }
}

const identity = (file: File) =>
  JSON.stringify([file.webkitRelativePath || file.name, file.size, file.lastModified, file.type]);

function addFiles(event: Event) {
  const input = event.currentTarget as HTMLInputElement;
  const limit = options.value?.max_file_bytes;
  if (limit === undefined) return;
  const existing = new Set(files.value.map((row) => identity(row.file)));
  let rejected = 0;
  for (const file of input.files || []) {
    const title = file.name.trim().slice(0, 150);
    if (!title || !file.size || file.size > limit) {
      rejected++;
    } else if (!existing.has(identity(file))) {
      existing.add(identity(file));
      files.value.push({ file, title, job: newJob(), status: "待上传" });
    }
  }
  input.value = "";
  if (rejected) ElMessage.warning(`${rejected} 个文件为空、文件名无效或超过 ${formatMiB(limit)}。`);
}

async function uploadFiles() {
  if (busy.value || !ready.value) return;
  busy.value = true;
  try {
    for (const row of files.value.filter((item) => !item.job.done)) {
      row.status = "上传中";
      try {
        await importFile(row.job, fields, row.title, row.file);
        row.status = "已登记";
      } catch {
        row.status = "上传失败，可重试";
      }
    }
    await loadList(0);
  } finally {
    busy.value = false;
  }
}

function releaseScanPages() {
  pages.value.forEach((page) => URL.revokeObjectURL(page.url));
  pages.value = [];
}

function resetScanState() {
  releaseScanPages();
  scanJob.value = newJob();
  scanTitle.value = "";
  scanLocked.value = false;
  scanAttempted.value = false;
  scanConflict.value = false;
  serverConflict.value = false;
  offline = undefined;
}

function resetExpiry(expiresAt: number) {
  clearTimeout(expireTimer);
  scanExpiry = expiresAt;
  if (!disposed) expireTimer = setTimeout(checkScanExpiry, Math.max(0, expiresAt - Date.now()));
}

function checkScanExpiry() {
  if (!scanExpiry || Date.now() < scanExpiry) return;
  uploadController?.abort();
  resetScanState();
  scanProgress.value = "本地扫描草稿已到期清理";
  void eraseScan();
}

function persistScan(includeEmpty = false) {
  clearTimeout(saveTimer);
  saveTimer = undefined;
  const current = vault;
  if (
    !current ||
    (!pages.value.length && !includeEmpty) ||
    (scanConflict.value && !serverConflict.value)
  )
    return Promise.resolve(false);
  const generation = sessionGeneration;
  const snapshot = JSON.parse(
    JSON.stringify({
      fields,
      title: scanTitle.value,
      job: scanJob.value,
      attempted: scanAttempted.value,
      locked: scanLocked.value,
      conflict: serverConflict.value,
      offline,
      pages: recordScanPages(pages.value),
    })
  ) as SavedScan;
  const files = pages.value.map((page) => page.file);
  persistChain = persistChain.then(async () => {
    if (sessionGeneration !== generation || (scanConflict.value && !serverConflict.value))
      return false;
    try {
      const expiresAt = await current.save(snapshot, files);
      if (sessionGeneration !== generation) return false;
      scanCacheStatus.value = "已加密暂存于此标签页";
      resetExpiry(expiresAt);
      return true;
    } catch (error) {
      if (sessionGeneration !== generation) return false;
      if (error instanceof ScanVaultConflict) {
        scanConflict.value = true;
        serverConflict.value = false;
      }
      scanCacheStatus.value = scanConflict.value
        ? "草稿已在其他标签页更新"
        : "本机暂存失败，请保持页面打开";
      return false;
    }
  });
  return persistChain;
}

function eraseScan() {
  clearTimeout(saveTimer);
  saveTimer = undefined;
  clearTimeout(expireTimer);
  scanExpiry = 0;
  sessionGeneration++;
  const current = vault;
  persistChain = persistChain.then(async () => {
    try {
      await current?.clear();
      return true;
    } catch {
      scanProgress.value = "本机暂存清理未确认，请重试清空";
      return false;
    }
  });
  return persistChain;
}

async function restoreScanDraft() {
  const session = scanSessionId(Auth?.getAccessToken() || "");
  if (!session) {
    scanCacheStatus.value = "仅在本页面保留";
    return;
  }
  const generation = ++sessionGeneration;
  scanRestoring.value = true;
  try {
    await persistChain;
    const current = await openScanVault<SavedScan>(session);
    if (generation !== sessionGeneration || disposed) return;
    vault = current;
    const saved = await current.read();
    if (generation !== sessionGeneration || disposed) return;
    vaultReady.value = true;
    if (saved && options.value?.can_create) {
      const { state, files } = saved;
      resetScanState();
      Object.assign(fields, state.fields);
      scanTitle.value = state.title;
      scanJob.value = state.job;
      scanAttempted.value = state.attempted;
      scanLocked.value = state.locked;
      scanConflict.value = serverConflict.value = Boolean(state.conflict);
      offline = state.offline;
      pages.value = restoreScanPages(state, files);
      mode.value = "scan";
      scanCacheStatus.value = "已恢复加密草稿";
      resetExpiry(saved.expiresAt);
    } else if (saved && options.value && !options.value.can_create) {
      await current.clear();
    } else {
      if (scanConflict.value) resetScanState();
      scanCacheStatus.value = "等待加密暂存";
    }
  } catch {
    vaultReady.value = false;
    vault = undefined;
    scanCacheStatus.value = "本机加密暂存不可用，请保持页面打开";
  } finally {
    if (generation === sessionGeneration) scanRestoring.value = false;
  }
}

async function openOfflineScanner() {
  if (!options.value || !vault || !online.value || scanPreparing.value || scanAttempted.value)
    return;
  const limits = options.value;
  const generation = sessionGeneration;
  scanPreparing.value = true;
  try {
    const appBase = new URL(import.meta.env.BASE_URL.replace(/\/?$/, "/"), location.origin);
    const shell = new URL("scan-offline/index.html", appBase);
    const worker = new URL("worker.js", shell);
    worker.searchParams.set("release", String(__APP_INFO__.buildTimestamp));
    const registration = await navigator.serviceWorker.register(worker.href, {
      updateViaCache: "none",
    });
    const deadline = Date.now() + 20_000;
    while (
      registration.active?.scriptURL !== worker.href ||
      registration.active.state !== "activated"
    ) {
      if (
        generation !== sessionGeneration ||
        disposed ||
        !navigator.onLine ||
        Date.now() >= deadline
      )
        throw new Error("Offline shell unavailable");
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    if (generation !== sessionGeneration || disposed) return;
    offline = {
      returnPath: location.pathname + location.search + location.hash,
      maxPages: limits.max_scan_pages,
      maxFileBytes: limits.max_file_bytes,
      maxScanBytes: limits.max_scan_bytes,
    };
    if ((await persistScan(true)) && generation === sessionGeneration && !disposed)
      location.assign(shell.href);
    else scanProgress.value = "本机加密暂存未完成，请重试";
  } catch {
    scanProgress.value = "离线页面尚未准备好，可在当前页面继续采集";
  } finally {
    scanPreparing.value = false;
  }
}

async function forkScan() {
  if (!scanConflict.value) return;
  const confirmed = await ElMessageBox.confirm(
    "保留当前照片和裁边作为新任务。请先确认原任务未登记相同材料。",
    "另建扫描草稿"
  ).catch(() => false);
  if (!confirmed) return;
  try {
    await persistChain;
    if (!serverConflict.value) {
      const session = scanSessionId(Auth?.getAccessToken() || "");
      if (!session) throw new Error("Scan session ended");
      vault = await openScanVault<SavedScan>(session, { fork: true });
    }
    scanJob.value = newJob();
    scanLocked.value = scanAttempted.value = scanConflict.value = serverConflict.value = false;
    offline = undefined;
    scanProgress.value = "已保留照片，请核对采集信息后上传新草稿";
    await persistScan();
  } catch {
    scanProgress.value = "无法另建加密草稿，请检查当前会话和存储";
  }
}

function retryScanConflict() {
  scanConflict.value = serverConflict.value = false;
  void uploadScan();
}

async function resetScan() {
  if (scanAttempted.value) {
    const confirmed = await ElMessageBox.confirm(
      "清空后将建立新的扫描任务，已创建的档案仍可在列表查看。",
      "清空扫描"
    ).catch(() => false);
    if (!confirmed) return;
  }
  resetScanState();
  scanProgress.value = "";
  await eraseScan();
}

function sessionCleared() {
  sessionGeneration++;
  clearTimeout(saveTimer);
  saveTimer = undefined;
  clearTimeout(expireTimer);
  scanExpiry = 0;
  uploadController?.abort();
  vault = undefined;
  vaultReady.value = false;
  scanRestoring.value = false;
  resetScanState();
}

function updateOnline() {
  online.value = navigator.onLine;
  if (!online.value && uploadController) {
    uploadController.abort();
    scanProgress.value = "上传已暂停，重连后可继续";
  }
  if (online.value && pages.value.length && !busy.value && !scanConflict.value)
    scanProgress.value = "已重连，核对后可继续同步";
}

watch(
  [fields, scanTitle, scanJob, scanAttempted, scanLocked, pages, serverConflict],
  () => {
    if (!vault || scanRestoring.value || disposed) return;
    clearTimeout(saveTimer);
    if (pages.value.length) {
      scanCacheStatus.value = "正在加密暂存";
      saveTimer = setTimeout(() => void persistScan(), 250);
    }
  },
  { deep: true, flush: "sync" }
);

async function uploadScan() {
  checkScanExpiry();
  if (
    busy.value ||
    !online.value ||
    scanPreparing.value ||
    scanRestoring.value ||
    scanConflict.value ||
    !ready.value ||
    !pages.value.length ||
    !scanTitle.value.trim()
  )
    return;
  if (!scanner.value?.isValid()) {
    ElMessage.warning("请检查每一页图片和裁边框。");
    return;
  }
  busy.value = true;
  scanLocked.value = true;
  scanAttempted.value = true;
  scanProgress.value = "正在校验扫描原图";
  const controller = new AbortController();
  uploadController = controller;
  const checkpoint = async () => {
    await persistScan();
    controller.signal.throwIfAborted();
    if (scanConflict.value) throw new ScanVaultConflict();
  };
  try {
    await checkpoint();
    await submitScan(
      scanJob.value,
      fields,
      scanTitle.value.trim(),
      pages.value,
      (label) => {
        scanProgress.value = label;
      },
      { signal: controller.signal, checkpoint }
    );
    controller.signal.throwIfAborted();
    resetScanState();
    await eraseScan();
    scanProgress.value = "扫描 PDF 已登记，原图已保留";
    await loadList(0);
  } catch (error) {
    if (controller.signal.aborted || disposed) return;
    const status = intakeStatus(error);
    if ([403, 404, 409].includes(status || 0)) {
      scanConflict.value = serverConflict.value = true;
      scanProgress.value = "服务器任务或权限已变化，请先核对原任务";
    } else if ([413, 422].includes(status || 0)) {
      scanJob.value.uploadKey = newKey();
      scanLocked.value = false;
      if (!scanJob.value.draft) scanAttempted.value = false;
      scanProgress.value = "请调整图片或页数后重新提交";
    } else {
      scanProgress.value = scanConflict.value
        ? "请恢复其他标签页保存的草稿"
        : "上传未完成，可从已接收的页或分片继续";
    }
  } finally {
    uploadController = undefined;
    if (pages.value.length && !controller.signal.aborted) void persistScan();
    busy.value = false;
  }
}

onMounted(() => {
  window.addEventListener("online", updateOnline);
  window.addEventListener("offline", updateOnline);
  window.addEventListener(scanClearedEvent, sessionCleared);
  window.addEventListener("pageshow", checkScanExpiry);
  document.addEventListener("visibilitychange", checkScanExpiry);
  void initialize();
  void loadList(0);
});

watch(
  () => props.scanTarget,
  (target) => {
    if (target && canSwitch()) mode.value = "scan";
  },
  { immediate: true }
);

watch(
  () => props.selectedVersion,
  (target) => {
    if (target) void openDetail(target.id);
  },
  { immediate: true }
);

watch(
  () => props.workTarget,
  (target) => {
    if (target) workItemsOpen.value = true;
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  detailRequest++;
  disposed = true;
  uploadController?.abort();
  if (saveTimer !== undefined && pages.value.length) void persistScan();
  clearTimeout(expireTimer);
  window.removeEventListener("online", updateOnline);
  window.removeEventListener("offline", updateOnline);
  window.removeEventListener(scanClearedEvent, sessionCleared);
  window.removeEventListener("pageshow", checkScanExpiry);
  document.removeEventListener("visibilitychange", checkScanExpiry);
  pages.value.forEach((page) => URL.revokeObjectURL(page.url));
});
</script>

<style scoped>
.archive-panel {
  display: grid;
  gap: 1.25rem;
  min-width: 0;
}
.archive-panel h3 {
  margin: 0.5rem 0;
  font-weight: 600;
}
.metadata {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
  gap: 0 0.75rem;
}
.metadata :deep(.el-select) {
  width: 100%;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.hint {
  margin: 0.5rem 0;
  color: var(--el-text-color-secondary);
}
.file-list {
  display: grid;
  gap: 0.5rem;
  max-height: 22rem;
  overflow: auto;
  margin: 0.75rem 0 0;
  padding: 0;
}
.file-list li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 0.5rem;
  overflow-wrap: anywhere;
}
.scan-submit,
.pagination {
  margin-top: 0.75rem;
}
.detail {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.5rem 0.75rem;
  margin: 0;
}
.detail dt {
  color: var(--el-text-color-secondary);
}
.detail dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
