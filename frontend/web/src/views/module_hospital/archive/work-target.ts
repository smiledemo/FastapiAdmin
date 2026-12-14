export type WorkKind = "archive_approval" | "custody" | "watermark_exemption";

export type WorkTarget = {
  kind: WorkKind | "archive_delivery" | "archive_disposition";
  versionId: number;
  recordId?: number;
  withdrawn?: boolean;
};
