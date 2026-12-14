import CryptoJS from "crypto-js";
import type { AxiosRequestConfig } from "axios";
import { request } from "@utils";

import { newKey, type ScanPage } from "./scan-page";
export { formatMiB, newKey, type ScanPage } from "./scan-page";

type Metadata = { sha256: string; byte_size: number; media_type: string };
type Session = {
  upload_id: string;
  object_id: number | null;
  pages?: Record<string, { complete: boolean; parts: number[] }>;
};
const scanPartBytes = 1024 * 1024;
const fileMediaTypes: Record<string, string> = {
  pdf: "application/pdf",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  webp: "image/webp",
  txt: "text/plain",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
};

export type DraftFields = {
  directory_id?: number;
  category_id?: number;
  owner_dept_id?: number;
  campus_ids: number[];
  classification: number;
};
export type Draft = { id: number; resource_id: number };
export type IntakeJob = {
  key: string;
  uploadKey: string;
  draft?: Draft;
  done?: boolean;
};

export function newJob(): IntakeJob {
  return { key: newKey(), uploadKey: newKey() };
}

type IntakeRequest = AxiosRequestConfig & {
  showSuccessMessage?: boolean;
  showErrorMessage?: boolean;
};

export async function api<T>(path: string, config?: IntakeRequest): Promise<T> {
  const response = await request<{ data: T }>({
    ...config,
    url: "/hospital" + path,
    showSuccessMessage: false,
  } as IntakeRequest);
  return response.data.data;
}

export async function sha256(buffer: ArrayBuffer) {
  return crypto.subtle
    ? Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", buffer)), (byte) =>
        byte.toString(16).padStart(2, "0")
      ).join("")
    : CryptoJS.SHA256(CryptoJS.lib.WordArray.create(new Uint8Array(buffer))).toString();
}

async function describe(file: File): Promise<Metadata> {
  const extension = file.name.split(".").pop()?.toLowerCase() || "";
  return {
    sha256: await sha256(await file.arrayBuffer()),
    byte_size: file.size,
    media_type:
      file.type && file.type !== "application/octet-stream"
        ? file.type
        : fileMediaTypes[extension] || "application/octet-stream",
  };
}

function post<T>(path: string, data?: unknown, key?: string, signal?: AbortSignal) {
  return api<T>(path, {
    method: "post",
    signal,
    data,
    headers: key ? { "Idempotency-Key": key } : undefined,
    timeout: 120_000,
    validateStatus: (status) => (status >= 200 && status < 300) || [410, 413, 422].includes(status),
  });
}

function put(path: string, file: Blob, signal?: AbortSignal) {
  return api(path, {
    method: "put",
    signal,
    data: file,
    headers: { "Content-Type": "application/octet-stream" },
    timeout: 120_000,
  });
}

async function draftFor(job: IntakeJob, fields: DraftFields, title: string, signal?: AbortSignal) {
  job.draft ||= await post<Draft>("/archives", { ...fields, title }, job.key, signal);
  return job.draft;
}

export function intakeStatus(error: unknown) {
  const failure = error as {
    name?: string;
    code?: number;
    status?: number;
    response?: { status: number };
  } | null;
  return (
    failure?.status ??
    failure?.response?.status ??
    (failure?.name === "HttpError" ? failure.code : undefined)
  );
}

async function scanRequest<T>(
  path: string,
  config: IntakeRequest,
  signal?: AbortSignal
): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    signal?.throwIfAborted();
    try {
      return await api<T>(path, { timeout: 120_000, ...config, signal, showErrorMessage: false });
    } catch (error) {
      const status = intakeStatus(error);
      if (
        attempt ||
        signal?.aborted ||
        !navigator.onLine ||
        (status && ![408, 502, 503, 504].includes(status))
      )
        throw error;
      await new Promise((resolve) => setTimeout(resolve, 650));
    }
  }
}

async function beginSession(
  job: IntakeJob,
  endpoint: string,
  metadata: unknown,
  signal?: AbortSignal,
  checkpoint?: () => Promise<void>
) {
  try {
    return await post<Session>(endpoint, metadata, job.uploadKey, signal);
  } catch (error) {
    if (intakeStatus(error) !== 410) throw error;
    job.uploadKey = newKey();
    await checkpoint?.();
    return post<Session>(endpoint, metadata, job.uploadKey, signal);
  }
}

export async function importFile(job: IntakeJob, fields: DraftFields, title: string, file: File) {
  const draft = await draftFor(job, fields, title);
  const endpoint = `/resources/${draft.resource_id}/uploads`;
  const session = await beginSession(job, endpoint, await describe(file));
  if (!session.object_id) {
    const path = `${endpoint}/${session.upload_id}`;
    await put(path + "/content", file);
    await post(path + "/confirm");
  }
  job.done = true;
}

type ScanMetadata = Metadata & { part_hashes?: string[] };

const scanMetadata = new WeakMap<File, ScanMetadata>();

function scanPart(file: File, index: number) {
  return file.slice(index * scanPartBytes, (index + 1) * scanPartBytes);
}

async function describeScanPage(file: File, signal?: AbortSignal) {
  const existing = scanMetadata.get(file);
  if (existing) return existing;
  const metadata: ScanMetadata = await describe(file);
  if (file.size > scanPartBytes) {
    metadata.part_hashes = [];
    for (let index = 0; index * scanPartBytes < file.size; index++) {
      signal?.throwIfAborted();
      metadata.part_hashes.push(await sha256(await scanPart(file, index).arrayBuffer()));
    }
  }
  scanMetadata.set(file, metadata);
  return metadata;
}

export async function submitScan(
  job: IntakeJob,
  fields: DraftFields,
  title: string,
  pages: ScanPage[],
  progress: (label: string) => void,
  options: { signal?: AbortSignal; checkpoint?: () => Promise<void> } = {}
) {
  const { signal, checkpoint } = options;
  const manifest: (ScanMetadata & {
    corners: ScanPage["corners"];
    device_at?: string;
    treatment?: ScanPage["treatment"];
  })[] = [];
  for (const page of pages) {
    signal?.throwIfAborted();
    manifest.push({
      ...(await describeScanPage(page.file, signal)),
      corners: page.corners,
      device_at: page.deviceAt,
      treatment: page.treatment,
    });
  }
  job.draft ||= await scanRequest<Draft>(
    "/archives",
    {
      method: "post",
      data: { ...fields, title },
      headers: { "Idempotency-Key": job.key },
    },
    signal
  );
  const draft = job.draft;
  await checkpoint?.();
  const endpoint = `/resources/${draft.resource_id}/scans`;
  for (let renewal = 0; ; renewal++) {
    try {
      const session = await scanRequest<Session>(
        endpoint,
        {
          method: "post",
          data: { pages: manifest },
          headers: { "Idempotency-Key": job.uploadKey },
        },
        signal
      );
      if (!session.object_id) await sendPages(session, endpoint);
      job.done = true;
      return;
    } catch (error) {
      if (renewal || intakeStatus(error) !== 410) throw error;
      job.uploadKey = newKey();
      await checkpoint?.();
      progress("上传会话已更新，将继续同步同一档案");
    }
  }

  async function sendPages(session: Session, endpoint: string) {
    const path = `${endpoint}/${session.upload_id}`;
    const putScan = (url: string, data: Blob) =>
      scanRequest(
        url,
        {
          method: "put",
          data,
          headers: { "Content-Type": "application/octet-stream" },
        },
        signal
      );
    for (const [index, page] of pages.entries()) {
      const position = index + 1;
      const receipt = session.pages?.[position];
      if (receipt?.complete) continue;
      const parts = manifest[index]?.part_hashes;
      if (!parts) {
        progress(`正在上传第 ${position} / ${pages.length} 页`);
        await putScan(`${path}/pages/${position}`, page.file);
        continue;
      }
      const received = new Set(receipt?.parts);
      for (let part = 0; part < parts.length; part++) {
        if (received.has(part + 1)) continue;
        progress(
          `正在上传第 ${position} / ${pages.length} 页（分片 ${part + 1} / ${parts.length}）`
        );
        await putScan(`${path}/pages/${position}/parts/${part + 1}`, scanPart(page.file, part));
      }
    }
    progress("正在生成并登记扫描 PDF");
    await scanRequest(path + "/confirm", { method: "post" }, signal);
  }
}
