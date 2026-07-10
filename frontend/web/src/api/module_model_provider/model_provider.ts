import { request } from "@utils";

// API 前缀来自分系统包 module_xxx → /xxx
// 对齐 module_example/demo：业务接口固定为 /{prefix}/{module_name}
const API_PATH = "/model_provider/model_provider";

const ModelProviderAPI = {
  getModelProviderList(query: ModelProviderPageQuery) {
    return request<ApiResponse<PageResult<ModelProviderTable>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  getModelProviderDetail(query: number) {
    return request<ApiResponse<ModelProviderTable>>({
      url: `${API_PATH}/detail/${query}`,
      method: "get",
    });
  },

  createModelProvider(body: ModelProviderForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/create`,
      method: "post",
      data: body,
    });
  },

  updateModelProvider(id: number, body: ModelProviderForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/update/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteModelProvider(body: number[]) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete`,
      method: "delete",
      data: body,
    });
  },

  batchModelProvider(body: BatchType) {
    return request<ApiResponse>({
      url: `${API_PATH}/status/batch`,
      method: "patch",
      data: body,
    });
  },

  exportModelProvider(body: ModelProviderPageQuery) {
    return request<Blob>({
      url: `${API_PATH}/export`,
      method: "post",
      data: body,
      responseType: "blob",
    });
  },

  downloadTemplateModelProvider() {
    return request<ApiResponse>({
      url: `${API_PATH}/download/template`,
      method: "post",
      responseType: "blob",
    });
  },

  importModelProvider(body: FormData) {
    return request<ApiResponse>({
      url: `${API_PATH}/import`,
      method: "post",
      data: body,
      headers: {
        "Content-Type": "multipart/form-data",
      },
    });
  },
};

export default ModelProviderAPI;

// ------------------------------
// TS 类型声明
// ------------------------------

/** 列表查询参数 */
export interface ModelProviderPageQuery extends PageQuery {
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
  capabilities?: Record<string, unknown>;
  enabled_models?: Record<string, unknown>;
  headers_json?: Record<string, unknown>;
  extra_json?: Record<string, unknown>;
  is_enabled?: boolean;
  is_builtin?: boolean;
  is_deleted?: boolean;
  deleted_time?: string;
  created_id?: number;
  updated_id?: number;
  deleted_id?: number;
  created_time?: string[];
  updated_time?: string[];
  created_id?: number;
  updated_id?: number;
}

/** 列表展示项 */
export interface ModelProviderTable extends BaseType {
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
  capabilities?: Record<string, unknown>;
  enabled_models?: Record<string, unknown>;
  headers_json?: Record<string, unknown>;
  extra_json?: Record<string, unknown>;
  is_enabled?: boolean;
  is_builtin?: boolean;
  is_deleted?: boolean;
  deleted_time?: string;
  tenant_id?: number;
  created_id?: number;
  updated_id?: number;
  deleted_id?: number;
  created_by?: CommonType;
  updated_by?: CommonType;
  deleted_by?: CommonType;
}

/** 新增/修改表单参数 */
export interface ModelProviderForm extends BaseFormType {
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
  capabilities?: Record<string, unknown>;
  enabled_models?: Record<string, unknown>;
  headers_json?: Record<string, unknown>;
  extra_json?: Record<string, unknown>;
  is_enabled?: boolean;
  is_builtin?: boolean;
  is_deleted?: boolean;
  deleted_time?: string;
  deleted_id?: number;
}
