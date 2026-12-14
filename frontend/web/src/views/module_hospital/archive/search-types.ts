export type IndexState = {
  status: "unindexed" | "queued" | "ready" | "metadata_only" | "failed" | "withdrawn";
  projection: "disabled" | "pending" | "ready" | "retrying" | "remove_pending" | "removed";
  chunk_count: number;
  can_rebuild?: boolean;
};
export const indexLabels: Record<IndexState["status"], string> = {
  unindexed: "待索引",
  queued: "等待构建",
  ready: "正文可检索",
  metadata_only: "元数据可检索",
  failed: "正文索引失败",
  withdrawn: "索引已撤下",
};

export type EvidenceSource = {
  version_id: number;
  version_no: number;
  title: string;
  chunk_key?: string;
  page_label?: string;
};
