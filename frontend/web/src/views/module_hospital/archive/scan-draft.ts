import { type DraftFields, type IntakeJob } from "./intake";
import { type ScanPage } from "./scan-page";

export type OfflineScan = {
  returnPath: string;
  maxPages: number;
  maxFileBytes: number;
  maxScanBytes: number;
};

export type SavedScan = {
  fields: DraftFields;
  title: string;
  job: IntakeJob;
  attempted: boolean;
  locked: boolean;
  conflict?: boolean;
  offline?: OfflineScan;
  pages: Pick<ScanPage, "id" | "corners" | "deviceAt" | "treatment">[];
};

export function recordScanPages(pages: ScanPage[]) {
  return pages.map(({ id, corners, deviceAt, treatment }) => ({
    id,
    corners,
    deviceAt,
    treatment,
  }));
}

export function restoreScanPages(state: SavedScan, files: File[]): ScanPage[] {
  if (files.length !== state.pages.length) throw new Error("Invalid scan draft");
  return files.map((file, index) => {
    const page = state.pages[index];
    if (!page) throw new Error("Missing scan page");
    return { ...page, file, url: URL.createObjectURL(file) };
  });
}
