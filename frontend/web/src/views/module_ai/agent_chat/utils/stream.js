/** 可跨网络分块解析 SSE；重连时由调用方保存最后事件 ID。 */
export async function consumeSse(body, onEvent, signal) {
  if (!body) throw new Error("浏览器未返回事件流");
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const dispatch = (block) => {
    let event = "message",
      id = "";
    const data = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("id:")) id = line.slice(3).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length) onEvent({ event, id, data: JSON.parse(data.join("\n")) });
  };
  try {
    while (!signal?.aborted) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      // CRLF 可横跨两个网络块，先保留尾端 CR。
      buffer = buffer.replace(/\r\n/g, "\n");
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        dispatch(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
      }
      if (done) break;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function messageText(content) {
  if (typeof content === "string") return content;
  return Array.isArray(content)
    ? content.map((part) => part.text || part.content || "").join("")
    : "";
}
export const running = (run) => ["pending", "running", "cancel_requested"].includes(run.status);

/** 排队输入不能穿插进上一次回复；resume 消息归并到原请求。 */
export function orderedHistory(messages, runs) {
  const byId = new Map(runs.map((run) => [run.id, run]));
  const order = new Map(runs.map((run, index) => [run.id, index]));
  const root = (runId) => {
    const seen = new Set();
    while (byId.get(runId)?.resumed_from_run_id && !seen.has(runId)) {
      seen.add(runId);
      runId = byId.get(runId).resumed_from_run_id;
    }
    return runId;
  };
  return messages
    .filter(
      (message) => message.role !== "system" && byId.get(message.run_id)?.status !== "pending"
    )
    .map((message, index) => ({ message, index }))
    .sort(
      (a, b) =>
        (order.get(root(a.message.run_id)) ?? -1) - (order.get(root(b.message.run_id)) ?? -1) ||
        a.index - b.index
    )
    .map(({ message }) => message);
}
