import { request } from "@utils";

// 后端模块 module_knowledge → 容器前缀 /knowledge；路由前缀 /knowledge_bases
const API_PATH = "/knowledge/knowledge_bases";
const GRAPH_API_PATH = "/knowledge/knowledge_graph";
const EVALUATION_API_PATH = "/knowledge/knowledge_evaluation";

const KnowledgeBaseAPI = {
  getKnowledgeBaseList(query: KnowledgeBasePageQuery) {
    return request<ApiResponse<PageResult<KnowledgeBaseTable>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  getKnowledgeBaseDetail(id: number) {
    return request<ApiResponse<KnowledgeBaseTable>>({
      url: `${API_PATH}/detail/${id}`,
      method: "get",
    });
  },

  createKnowledgeBase(body: KnowledgeBaseForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/create`,
      method: "post",
      data: body,
    });
  },

  updateKnowledgeBase(id: number, body: KnowledgeBaseForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/update/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteKnowledgeBase(body: number[]) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete`,
      method: "delete",
      data: body,
    });
  },

  exportKnowledgeBase(body: KnowledgeBasePageQuery) {
    return request<Blob>({
      url: `${API_PATH}/export`,
      method: "post",
      data: body,
      responseType: "blob",
    });
  },

  downloadTemplateKnowledgeBase() {
    return request<ApiResponse>({
      url: `${API_PATH}/download/template`,
      method: "post",
      responseType: "blob",
    });
  },

  importKnowledgeBase(body: FormData) {
    return request<ApiResponse>({
      url: `${API_PATH}/import`,
      method: "post",
      data: body,
      headers: {
        "Content-Type": "multipart/form-data",
      },
    });
  },

  getChunkPresets() {
    return request<ApiResponse<ChunkPreset[]>>({
      url: `${API_PATH}/chunk-presets`,
      method: "get",
    });
  },

  getDatabaseInfo(kbId: string) {
    return request<ApiResponse<KnowledgeBaseDatabaseInfo>>({
      url: `${API_PATH}/databases/${kbId}`,
      method: "get",
    });
  },

  updateManualIndexConfig(kbId: string, config: ChunkingConfig | null) {
    return request<ApiResponse<ChunkingConfig | null>>({
      url: `${API_PATH}/databases/${kbId}/manual-index-config`,
      method: "put",
      data: { manual_index_config: config },
    });
  },

  queryTest(kbId: string, query: string, meta: Record<string, unknown> = {}) {
    return request<ApiResponse<KnowledgeQueryResult[]>>({
      url: `${API_PATH}/databases/${kbId}/query-test`,
      method: "post",
      data: { query, meta },
    });
  },

  getSampleQuestions(kbId: string) {
    return request<ApiResponse<SampleQuestionsResult>>({
      url: `${API_PATH}/databases/${kbId}/sample-questions`,
      method: "get",
    });
  },

  getDocuments(kbId: string, query: KnowledgeDocumentQuery) {
    return request<ApiResponse<PageResult<KnowledgeDocument>>>({
      url: `${API_PATH}/databases/${kbId}/documents`,
      method: "get",
      params: query,
    });
  },

  /** 获取可用于 PDF / 图片文件的 OCR 引擎。 */
  getOcrEngineOptions() {
    return request<ApiResponse<OcrEngineOptionsResponse>>({
      url: `${API_PATH}/ocr/options`,
      method: "get",
    });
  },

  /** 检测全部 OCR 引擎的当前可用状态。 */
  getOcrHealth() {
    return request<ApiResponse<OcrHealthResponse>>({
      url: `${API_PATH}/ocr/health`,
      method: "get",
    });
  },

  /** 获取当前知识库支持上传的文件扩展名。 */
  getSupportedFileTypes() {
    return request<ApiResponse<string[]>>({
      url: `${API_PATH}/files/supported-types`,
      method: "get",
    });
  },

  /** 上传单个知识库文件，返回后续创建文档所需的存储信息。 */
  uploadDocumentFile(kbId: string, file: File, onProgress?: (percentage: number) => void) {
    const body = new FormData();
    body.append("file", file);
    return request<ApiResponse<KnowledgeFileUploadResult>>({
      url: `${API_PATH}/files/upload`,
      method: "post",
      params: { kb_id: kbId },
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
      onUploadProgress: (event) => {
        const percentage = event.total ? Math.round((event.loaded / event.total) * 100) : 0;
        onProgress?.(Math.min(percentage, 100));
      },
    });
  },

  /** 将已上传的文件提交到知识库进行解析和可选的自动入库。 */
  addDocuments(kbId: string, body: AddKnowledgeDocumentsBody) {
    return request<ApiResponse<AddKnowledgeDocumentsResult>>({
      url: `${API_PATH}/databases/${kbId}/documents`,
      method: "post",
      data: body,
    });
  },

  /** 手动触发指定文档入库。 */
  indexDocuments(kbId: string, fileIds: string[], params: Record<string, unknown> = {}) {
    return request<ApiResponse<AddKnowledgeDocumentsResult>>({
      url: `${API_PATH}/databases/${kbId}/documents/index`,
      method: "post",
      data: { file_ids: fileIds, params },
    });
  },

  /** 查询知识库文档处理任务状态。 */
  getDocumentTask(kbId: string, taskId: string) {
    return request<ApiResponse<KnowledgeDocumentTask>>({
      url: `${API_PATH}/databases/${kbId}/tasks/${taskId}`,
      method: "get",
    });
  },

  getGraphSubgraph(kbId: string, params: GraphQueryParams) {
    return request<ApiResponse<KnowledgeGraphData>>({
      url: `${GRAPH_API_PATH}/subgraph`,
      method: "get",
      params: { kb_id: kbId, ...params },
    });
  },

  getGraphBuildStatus(kbId: string) {
    return request<ApiResponse<GraphBuildStatus>>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/status`,
      method: "get",
    });
  },

  configureGraphBuild(kbId: string, body: GraphBuildConfigBody) {
    return request<ApiResponse>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/config`,
      method: "post",
      data: body,
    });
  },

  startGraphBuild(kbId: string) {
    return request<ApiResponse<{ task_id?: string; status?: string }>>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/index`,
      method: "post",
    });
  },

  getGraphFailedChunks(kbId: string, limit = 10) {
    return request<ApiResponse<GraphFailedChunksResult>>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/failed-chunks`,
      method: "get",
      params: { limit },
    });
  },

  resetGraphBuild(kbId: string) {
    return request<ApiResponse>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/reset`,
      method: "post",
      data: { clear_extraction_result: true, clear_config: true },
    });
  },

  reconcileGraphBuild(kbId: string, mode: "failed" | "all_vectors" = "failed") {
    return request<ApiResponse<{ task_id?: string; status?: string }>>({
      url: `${GRAPH_API_PATH}/databases/${kbId}/graph-build/reconcile`,
      method: "post",
      data: { mode },
    });
  },

  listEvaluationDatasets(kbId: string) {
    return request<ApiResponse<EvaluationDataset[]>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/datasets`,
      method: "get",
    });
  },
  getEvaluationDataset(kbId: string, datasetId: string, page = 1, pageSize = 50) {
    return request<ApiResponse<EvaluationDatasetDetail>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/datasets/${datasetId}`,
      method: "get",
      params: { page, page_size: pageSize },
    });
  },
  uploadEvaluationDataset(kbId: string, body: FormData) {
    return request<ApiResponse<EvaluationDataset>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/datasets/upload`,
      method: "post",
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  generateEvaluationDataset(kbId: string, body: EvaluationGenerateBody) {
    return request<ApiResponse<{ dataset_id: string; task_id: string }>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/datasets/generate`,
      method: "post",
      data: body,
    });
  },
  resumeEvaluationDataset(kbId: string, datasetId: string) {
    return request<ApiResponse>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/datasets/${datasetId}/resume`,
      method: "post",
    });
  },
  downloadEvaluationDataset(datasetId: string) {
    return request<Blob>({
      url: `${EVALUATION_API_PATH}/datasets/${datasetId}/download`,
      method: "get",
      responseType: "blob",
    });
  },
  deleteEvaluationDataset(datasetId: string) {
    return request<ApiResponse>({
      url: `${EVALUATION_API_PATH}/datasets/${datasetId}`,
      method: "delete",
    });
  },
  listEvaluationRuns(kbId: string) {
    return request<ApiResponse<EvaluationRun[]>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/runs`,
      method: "get",
    });
  },
  runEvaluation(kbId: string, body: EvaluationRunBody) {
    return request<ApiResponse<{ run_id: string }>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/runs`,
      method: "post",
      data: body,
    });
  },
  getEvaluationRunResults(kbId: string, runId: string, params: EvaluationResultsQuery) {
    return request<ApiResponse<EvaluationRunResults>>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/runs/${runId}`,
      method: "get",
      params: { page: params.page, page_size: params.pageSize, result_filter: params.resultFilter },
    });
  },
  deleteEvaluationRun(kbId: string, runId: string) {
    return request<ApiResponse>({
      url: `${EVALUATION_API_PATH}/databases/${kbId}/runs/${runId}`,
      method: "delete",
    });
  },
};

export default KnowledgeBaseAPI;

export interface EvaluationDataset {
  dataset_id: string;
  name: string;
  description?: string;
  item_count?: number;
  has_gold_chunks?: boolean;
  has_gold_answers?: boolean;
  created_at?: string;
  build_metadata?: { status?: string; progress?: number; message?: string; error_message?: string };
}
export interface EvaluationDatasetItem {
  item_id?: string;
  item_index: number;
  query: string;
  gold_chunk_ids?: string[];
  gold_answer?: string;
}
export interface EvaluationDatasetDetail extends EvaluationDataset {
  items: EvaluationDatasetItem[];
  pagination: { current_page: number; page_size: number; total_items: number; total_pages: number };
}
export interface EvaluationRun {
  run_id: string;
  name?: string;
  dataset_id?: string;
  status: string;
  started_at?: string;
  completed_at?: string;
  total_items?: number;
  completed_items?: number;
  progress?: number;
  message?: string;
  overall_score?: number;
  metrics?: Record<string, number>;
}
export interface EvaluationRunItem {
  item_index: number;
  query: string;
  gold_answer?: string;
  generated_answer?: string;
  retrieved_chunks?: unknown[];
  metrics?: Record<string, number | string>;
}
export interface EvaluationRunResults extends EvaluationRun {
  items: EvaluationRunItem[];
  pagination: { current_page: number; page_size: number; total: number; total_pages: number };
}
export interface EvaluationGenerateBody {
  name: string;
  description: string;
  count: number;
  neighbors_count: number;
  concurrency_count: number;
  llm_model_spec: string;
  generation_mode: "vector" | "graph_enhanced";
  graph_expand_top_k: number;
}
export interface EvaluationRunBody {
  dataset_id: string;
  name: string;
  model_config: { answer_llm: string; judge_llm: string };
}
export interface EvaluationResultsQuery {
  page: number;
  pageSize: number;
  resultFilter: string;
}

// ------------------------------
// TS 类型声明
// ------------------------------

/** 列表查询参数 */
export interface KnowledgeBasePageQuery extends PageQuery {
  kb_id?: string;
  name?: string;
  kb_type?: string;
  embedding_model_spec?: string;
  llm_model_spec?: string;
  is_published?: boolean;
  created_time?: string[];
  updated_time?: string[];
}

/** 分块策略预设 */
export interface ChunkPreset {
  value: string;
  label: string;
  description: string;
}

export interface ChunkParserConfig {
  chunk_token_num: number;
  overlapped_percent: number;
  delimiter: string;
  language: "Chinese" | "English";
}

export interface ChunkingConfig {
  chunk_preset_id: string;
  chunk_parser_config: ChunkParserConfig;
}

export interface KnowledgeQueryResult {
  content: string;
  score?: number;
  rerank_score?: number;
  distance?: number;
  metadata?: {
    source?: string;
    file_id?: string;
    chunk_id?: string;
    chunk_index?: number;
  };
  [key: string]: unknown;
}

export interface SampleQuestionsResult {
  questions: string[];
  count: number;
  kb_id: string;
}

/** 列表展示项 */
export interface KnowledgeBaseTable extends BaseType {
  kb_id?: string;
  name?: string;
  description?: string;
  kb_type?: string;
  embedding_model_spec?: string;
  llm_model_spec?: string;
  query_params?: Record<string, unknown>;
  additional_params?: Record<string, unknown> & { chunk_preset_id?: string };
  share_config?: Record<string, unknown>;
  is_published?: boolean;
  mindmap?: Record<string, unknown>;
  mindmap_file_ids?: Record<string, unknown>;
  mindmap_metadata?: Record<string, unknown>;
  sample_questions?: Record<string, unknown>;
  tenant_id?: number;
  created_id?: number;
  updated_id?: number;
  created_by?: CommonType;
  updated_by?: CommonType;
}

/** 新增/修改表单参数 */
export interface KnowledgeBaseForm extends BaseFormType {
  kb_id?: string;
  name?: string;
  description?: string;
  kb_type?: string;
  embedding_model_spec?: string;
  llm_model_spec?: string;
  query_params?: Record<string, unknown>;
  additional_params?: Record<string, unknown> & { chunk_preset_id?: string };
  is_published?: boolean;
  mindmap?: Record<string, unknown>;
  mindmap_file_ids?: Record<string, unknown>;
  mindmap_metadata?: Record<string, unknown>;
  sample_questions?: Record<string, unknown>;
}

/** 知识库配置页的基本信息和文件统计数据 */
export interface KnowledgeBaseDatabaseInfo {
  kb_id: string;
  name?: string;
  description?: string;
  embedding_model_spec?: string;
  additional_params?: Record<string, unknown> & { manual_index_config?: ChunkingConfig };
  stats?: KnowledgeBaseFileStats;
}

export interface KnowledgeBaseFileStats {
  file_count?: number;
  total_size?: number;
  chunk_count?: number;
  token_count?: number;
  pending_parse_count?: number;
  pending_index_count?: number;
}

/** 文件管理列表查询参数 */
export interface KnowledgeDocumentQuery {
  page: number;
  page_size: number;
  keyword?: string;
  status?: string;
}

/** 知识库文件列表项 */
export interface KnowledgeDocument extends BaseType {
  file_id?: string;
  filename?: string;
  original_filename?: string;
  file_type?: string;
  file_size?: number;
  chunk_count?: number;
  token_count?: number;
  status?: string;
  is_folder?: boolean;
  error_message?: string;
  created_time?: string;
}

export interface KnowledgeFileUploadResult {
  file_path: string;
  minio_path?: string;
  content_hash: string;
  size: number;
  filename: string;
  original_filename?: string;
  has_same_name?: boolean;
}

export interface AddKnowledgeDocumentsBody {
  items: string[];
  params: {
    content_type: "file";
    content_hashes: Record<string, string>;
    file_sizes: Record<string, number>;
    ocr_engine?: string;
    auto_index: boolean;
    chunk_preset_id?: string;
    chunk_parser_config?: ChunkParserConfig;
  };
}

export interface AddKnowledgeDocumentsResult {
  message?: string;
  status?: string;
  task_id?: string | number;
}

export interface KnowledgeDocumentTask {
  id: string;
  name: string;
  type: string;
  status: "pending" | "running" | "success" | "failed" | "cancelled" | string;
  progress: number;
  message?: string;
  error?: string;
  result?: {
    submitted?: number;
    failed?: number;
    items?: Array<Record<string, unknown>>;
  };
  created_at?: string;
  updated_at?: string;
}

export interface GraphQueryParams {
  node_label?: string;
  max_depth?: number;
  max_nodes?: number;
  exclude_chunk?: boolean;
}

export interface KnowledgeGraphNode {
  id: string;
  name: string;
  type?: string;
  labels?: string[];
  properties?: Record<string, unknown>;
}

export interface KnowledgeGraphEdge {
  id?: string;
  source_id: string;
  target_id: string;
  type?: string;
  properties?: Record<string, unknown>;
}

export interface KnowledgeGraphData {
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
}

export interface GraphBuildStatus {
  locked?: boolean;
  config?: {
    extractor_type?: string;
    extractor_options?: Record<string, unknown>;
  };
  total_chunks?: number;
  pending_chunks?: number;
  indexed_chunks?: number;
  structured_chunks?: number;
  extraction_counts?: Record<string, number>;
  vector_counts?: Record<string, number>;
  entity_count?: number;
  relationship_count?: number;
  build_task_status?: string;
  build_task_progress?: number;
}

export interface GraphBuildConfigBody {
  extractor_type: "llm";
  extractor_options: {
    model_spec: string;
    schema: string;
    concurrency_count: number;
    timeout_seconds: number;
    model_params: Record<string, unknown>;
  };
}

export interface GraphFailedChunk {
  chunk_id: string;
  chunk_index?: number;
  file_id?: string;
  content?: string;
  details?: { attempt_count?: number; last_error?: string };
}

export interface GraphFailedChunksResult {
  samples: GraphFailedChunk[];
}

export interface OcrEngineOption {
  engine_id: string;
  name?: string;
  label?: string;
  description?: string;
}

/** OCR 引擎选项接口返回数据。 */
export interface OcrEngineOptionsResponse {
  default_engine?: string;
  engines?: OcrEngineOption[];
}

export interface OcrEngineHealth {
  status?: "healthy" | "unhealthy" | "unavailable" | "error" | string;
  message?: string;
  details?: Record<string, unknown>;
}

export interface OcrHealthResponse {
  health?: Record<string, OcrEngineHealth>;
}
