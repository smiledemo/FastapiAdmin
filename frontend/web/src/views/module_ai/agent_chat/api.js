import { request } from "@utils";
import { Auth } from "@utils/auth";
import { consumeSse } from "./utils/stream";

const root = "/agents/chat-workspace";
const id = encodeURIComponent;
async function call(path, method = "get", data, options = {}) {
  try {
    const response = await request({
      url: root + path,
      method,
      ...(method === "get" ? { params: data } : { data }),
      ...(data instanceof FormData ? { headers: { "Content-Type": undefined } } : {}),
      timeout: 0,
      showSuccessMessage: false,
      ...options,
    });
    return response.data?.code === 0 && "data" in response.data
      ? response.data.data
      : response.data;
  } catch (caught) {
    const error =
      caught instanceof Error
        ? caught
        : Object.assign(new Error(caught.data?.msg || "请求失败"), {
            status: caught.status,
            data: caught.data,
          });
    const status =
      error.response?.status ??
      error.status ??
      (error.data !== undefined || Number(error.code) !== 400 ? Number(error.code) : undefined);
    if (Number.isInteger(status) && status >= 100 && status < 600) error.status = status;
    throw error;
  }
}
export const chatWorkspaceApi = {
  projects: () => call("/projects"),
  createProject: (data) => call("/projects", "post", data),
  renameProject: (projectId, name) => call(`/projects/${id(projectId)}`, "put", { name }),
  deleteProject: (projectId) => call(`/projects/${id(projectId)}`, "delete"),
  threads: (params) => call("/threads", "get", params),
  createThread: (data) => call("/threads", "post", data),
  updateThread: (threadId, data) => call(`/threads/${id(threadId)}`, "put", data),
  deleteThread: (threadId) => call(`/threads/${id(threadId)}`, "delete"),
  history: (threadId) => call(`/threads/${id(threadId)}/history`),
  send: (data) => call("/send", "post", data),
  cancel: (runId) => call(`/runs/${id(runId)}/cancel`, "post"),
  resume: (runId, data) => call(`/runs/${id(runId)}/resume`, "post", data),
  files: (threadId, path = "") => call(`/threads/${id(threadId)}/files`, "get", { path }),
  file: (threadId, path) => call(`/threads/${id(threadId)}/file`, "get", { path }),
  download: (threadId, path) =>
    call(
      `/threads/${id(threadId)}/file`,
      "get",
      { path, download: true },
      { responseType: "blob" }
    ),
  upload: (projectId, file) => {
    const form = new FormData();
    form.append("file", file);
    return call(`/projects/${id(projectId)}/attachments`, "post", form);
  },
  stream: async (runId, { signal, afterSeq = "0-0", onEvent }) => {
    const base = String(import.meta.env.VITE_APP_BASE_API || "").replace(/\/$/, "");
    const response = await fetch(
      `${base}${root}/runs/${id(runId)}/events?after_seq=${id(afterSeq)}`,
      {
        headers: { Authorization: `Bearer ${Auth.getAccessToken()}`, Accept: "text/event-stream" },
        signal,
      }
    );
    if (!response.ok) throw new Error(`读取运行事件失败 (${response.status})`);
    await consumeSse(response.body, onEvent, signal);
  },
};
