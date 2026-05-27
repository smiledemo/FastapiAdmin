import { request } from "@utils";

const API_PATH = "/model_provider/model-provider";

const ModelProviderAPI = {
  listProvider(query: ModelProviderPageQuery) {
    return request<ApiResponse<PageResult<ModelProviderTable>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  detailProvider(id: number) {
    return request<ApiResponse<ModelProviderTable>>({
      url: `${API_PATH}/detail/${id}`,
      method: "get",
    });
  },

  createProvider(body: ModelProviderForm) {
    return request<ApiResponse<ModelProviderTable>>({
      url: `${API_PATH}/create`,
      method: "post",
      data: body,
    });
  },

  updateProvider(id: number, body: ModelProviderForm) {
    return request<ApiResponse<ModelProviderTable>>({
      url: `${API_PATH}/update/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteProvider(id: number) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete/${id}`,
      method: "delete",
    });
  },

  listModel(query: ModelManagerPageQuery) {
    return request<ApiResponse<PageResult<ModelManagerTable>>>({
      url: `${API_PATH}/models-manager-list`,
      method: "get",
      params: query,
    });
  },

  detailModel(id: number) {
    return request<ApiResponse<ModelManagerTable>>({
      url: `${API_PATH}/models-manager-detail/${id}`,
      method: "get",
    });
  },

  createModel(body: ModelManagerForm) {
    return request<ApiResponse<ModelManagerTable>>({
      url: `${API_PATH}/create-manager-models`,
      method: "post",
      data: body,
    });
  },

  updateModel(id: number, body: ModelManagerForm) {
    return request<ApiResponse<ModelManagerTable>>({
      url: `${API_PATH}/update-manager-models/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteModel(id: number) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete-manager-models/${id}`,
      method: "delete",
    });
  },
};

export default ModelProviderAPI;

export interface ModelProviderPageQuery extends PageQuery {
  display_name?: string;
}

export interface ModelProviderTable extends BaseType {
  provider_id?: string;
  display_name?: string;
  provider_type?: string;
  base_url?: string;
  api_key_env?: string | null;
  api_key?: string | null;
  models_endpoint?: string | null;
  embedding_base_url?: string | null;
  embedding_models_endpoint?: string | null;
  rerank_base_url?: string | null;
  rerank_models_endpoint?: string | null;
  capabilities?: string[];
  is_enabled?: boolean;
  headers_json?: Record<string, any> | null;
  extra_json?: Record<string, any> | null;
}

export interface ModelProviderForm extends BaseFormType {
  provider_id?: string;
  display_name?: string;
  provider_type?: string;
  base_url?: string;
  api_key_env?: string | null;
  api_key?: string | null;
  models_endpoint?: string | null;
  embedding_base_url?: string | null;
  embedding_models_endpoint?: string | null;
  rerank_base_url?: string | null;
  rerank_models_endpoint?: string | null;
  capabilities?: string[];
  is_enabled?: boolean;
  headers_json?: Record<string, any> | null;
  extra_json?: Record<string, any> | null;
}

export interface ModelManagerPageQuery extends PageQuery {
  display_name?: string;
  model_provider_id?: number | string;
}

export interface ModelManagerTable extends BaseType {
  model_id?: string;
  model_provider_id?: number | string;
  display_name?: string | null;
  model_type?: string;
  protocol_override?: string | null;
  base_url_override?: string | null;
  dimension?: number | null;
  batch_size?: number | null;
}

export interface ModelManagerForm extends BaseFormType {
  model_id?: string;
  model_provider_id?: number | string;
  display_name?: string | null;
  model_type?: string;
  protocol_override?: string | null;
  base_url_override?: string | null;
  dimension?: number | null;
  batch_size?: number | null;
}
