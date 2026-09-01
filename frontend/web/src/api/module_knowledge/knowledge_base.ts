import { request } from "@utils";

// 后端模块 module_knowledge → 容器前缀 /knowledge；路由前缀 /knowledge_bases
const API_PATH = "/knowledge/knowledge_bases";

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
};

export default KnowledgeBaseAPI;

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
