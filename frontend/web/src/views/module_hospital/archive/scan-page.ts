export type Point = [number, number];
export type Corners = [Point, Point, Point, Point];
export type ScanTreatment = {
  shadow: boolean;
  rotation: 0 | 90 | 180 | 270;
  seam?: [number, number];
};
export type ScanPage = {
  id: string;
  file: File;
  url: string;
  corners: Corners;
  deviceAt?: string;
  treatment?: ScanTreatment;
};

export function pdfPageCount(pages: ScanPage[]) {
  return pages.reduce((count, page) => count + (page.treatment?.seam ? 2 : 1), 0);
}

export const formatMiB = (bytes: number) => (bytes / (1024 * 1024)).toLocaleString() + " MB";

export function fullFrame(): Corners {
  return [
    [0, 0],
    [1, 0],
    [1, 1],
    [0, 1],
  ];
}

export function validCorners(points: Corners) {
  return points.every(([ax, ay], index) => {
    const [bx, by] = points[((index + 1) % 4) as 0 | 1 | 2 | 3];
    const [cx, cy] = points[((index + 2) % 4) as 0 | 1 | 2 | 3];
    return (bx - ax) * (cy - by) - (by - ay) * (cx - bx) >= 0.0001;
  });
}

export function newKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, "0")
  ).join("");
}
