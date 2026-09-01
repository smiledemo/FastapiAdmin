import { request } from "@utils";

// 后端模块 module_knowledge → 容器前缀 /knowledge；路由前缀 /knowledge_share
const API_PATH = "/knowledge/knowledge_share";

const KnowledgeShareAPI = {
  getKnowledgeShare(kbId: number) {
    return request<ApiResponse<KnowledgeShareConfig>>({
      url: `${API_PATH}/${kbId}`,
      method: "get",
    });
  },

  saveKnowledgeShare(kbId: number, body: KnowledgeShareConfig) {
    return request<ApiResponse>({
      url: `${API_PATH}/${kbId}`,
      method: "put",
      data: body,
    });
  },
};

export default KnowledgeShareAPI;

// ------------------------------
// TS 类型声明
// ------------------------------

/** 单个 scope 的共享配置 */
export interface KnowledgeShareScope {
  /** custom 为编辑态；后端会按所选目标归一为 department、user 或 mixed。 */
  access_level: "global" | "department" | "user" | "mixed" | "custom";
  department_ids: number[];
  user_uids: string[];
}

/** 知识库共享配置（读 + 管理） */
export interface KnowledgeShareConfig {
  read: KnowledgeShareScope;
  manage: KnowledgeShareScope;
}
