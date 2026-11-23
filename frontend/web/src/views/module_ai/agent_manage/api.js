import { request } from "@utils";
async function call(url, method = "get", data) {
  try {
    const response = await request({
      url: `/agents${url}`,
      method,
      ...(method === "get" ? { params: data } : { data }),
      timeout: 0,
      showSuccessMessage: false,
    });
    return response.data?.code === 0 && "data" in response.data
      ? response.data.data
      : response.data;
  } catch (error) {
    // The reference autosave contract distinguishes a definitive 4xx from an
    // unknown network outcome; unknown outcomes must replay the same request ID.
    const status =
      error.response?.status ??
      error.status ??
      (error.data !== undefined || Number(error.code) !== 400 ? Number(error.code) : undefined);
    if (Number.isInteger(status) && status >= 100 && status < 600) error.status = status;
    throw error;
  }
}
export const agentApi = {
  models: () => call("/agent/models"),
  getAgents: ({ includeSubagents = false } = {}) =>
    call("/agent", "get", { include_subagents: includeSubagents }),
  getAgentBackends: () => call("/agent/backends"),
  getAgentDetail: (id) => call(`/agent/${encodeURIComponent(id)}`),
  createAgent: (data) => call("/agent", "post", data),
  updateAgent: (id, data) => call(`/agent/${encodeURIComponent(id)}`, "put", data),
  deleteAgent: (id) => call(`/agent/${encodeURIComponent(id)}`, "delete"),
  chat: (payload) => call("/scheduled-tasks/chat", "post", payload),
  resume: (id, payload) =>
    call(`/scheduled-tasks/runs/${encodeURIComponent(id)}/resume`, "post", payload),
  projects: () => call("/scheduled-tasks/projects"),
  createProject: (data) => call("/scheduled-tasks/projects", "post", data),
  history: (id) => call(`/scheduled-tasks/conversations/${encodeURIComponent(id)}`),
};
export const scheduledAgentApi = {
  list: () => call("/scheduled-tasks"),
  create: (data) => call("/scheduled-tasks", "post", data),
  update: (id, data) => call(`/scheduled-tasks/${encodeURIComponent(id)}`, "patch", data),
  runNow: (id, requestId) =>
    call(`/scheduled-tasks/${encodeURIComponent(id)}/run-now`, "post", { request_id: requestId }),
  remove: (id) => call(`/scheduled-tasks/${encodeURIComponent(id)}`, "delete"),
};
