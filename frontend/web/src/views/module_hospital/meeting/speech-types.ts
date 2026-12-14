export type Recording = {
  id: number;
  title: string;
  record_id: number | null;
  byte_size: number;
  media_type: string;
  status: "uploading" | "ready" | "expired";
  retention_days: number;
  expires_at: string;
  can_upload?: boolean;
};
export type Segment = {
  index: number;
  start_ms: number;
  end_ms: number;
  text: string;
  speaker: string | null;
};
export type SpeechJob = {
  id: number;
  status: "queued" | "running" | "ready" | "failed" | "expired";
  model: string;
  model_version: string;
  provider: string;
  error_code: string | null;
};
export type Version = {
  id: number;
  number: number;
  parent_id: number | null;
  reason: string | null;
  segment_count: number;
};
export const audioTypes: Record<string, string> = {
  wav: "audio/wav",
  mp3: "audio/mpeg",
  m4a: "audio/mp4",
  webm: "audio/webm",
  ogg: "audio/ogg",
  opus: "audio/ogg",
};
