<template>
  <div class="scanner">
    <div class="scan-actions">
      <ElButton :disabled="locked" @click="camera?.click()">拍照扫描</ElButton>
      <ElButton :disabled="locked" @click="gallery?.click()">选择图片</ElButton>
      <input
        ref="camera"
        type="file"
        accept="image/*"
        capture="environment"
        hidden
        @change="addPages"
      />
      <input
        ref="gallery"
        type="file"
        accept="image/jpeg,image/png,image/webp"
        multiple
        hidden
        @change="addPages"
      />
      <span>{{ pages.length }} 张原图 · PDF {{ outputPages }} / {{ maxPageCount }} 页</span>
    </div>
    <p v-if="selected" class="hint">
      拖动四角贴合纸张边缘，提交时会自动裁边、纠偏并按顺序合并为 PDF。
    </p>
    <p v-else class="hint">可连续拍照或从相册添加 JPEG、PNG、WebP，原图随 PDF 一并留存。</p>
    <template v-if="selected">
      <div :key="selected.id" class="scan-frame">
        <img
          :src="selected.url"
          :alt="'扫描第 ' + (activeIndex + 1) + ' 页'"
          draggable="false"
          @error="invalidImages.add(selected.id)"
        />
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <polygon :points="selected.corners.map(([x, y]) => `${x * 100},${y * 100}`).join(' ')" />
          <polyline v-if="seamPoints" :points="seamPoints" />
        </svg>
        <button
          v-for="([x, y], corner) of selected.corners"
          :key="corner"
          type="button"
          class="corner"
          :disabled="locked"
          :aria-label="cornerLabels[corner] + '裁边点，方向键微调'"
          :style="{ left: x * 100 + '%', top: y * 100 + '%' }"
          @pointerdown="startDrag"
          @pointermove="moveCorner($event, corner)"
          @keydown="nudge($event, corner)"
        >
          {{ corner + 1 }}
        </button>
      </div>
      <p v-if="invalidImages.has(selected.id)" role="alert">
        无法读取此图片，请移除后重新拍摄或选择。
      </p>
      <p v-else-if="!validCorners(selected.corners)" role="alert">
        请按左上、右上、右下、左下顺序围住纸张。
      </p>
      <div class="scan-actions">
        <ElCheckbox
          :model-value="selected.treatment?.shadow || false"
          :disabled="locked"
          @change="setShadow"
          >PDF 去阴影</ElCheckbox
        >
        <ElButton size="small" :disabled="locked" @click="rotate">顺时针旋转 90°</ElButton>
        <span v-if="selected.treatment?.rotation">输出方向 {{ selected.treatment.rotation }}°</span>
        <ElCheckbox
          :model-value="Boolean(selected.treatment?.seam)"
          :disabled="locked || (!selected.treatment?.seam && outputPages >= maxPageCount)"
          @change="setSplit"
          >拆分书刊跨页</ElCheckbox
        >
      </div>
      <div v-if="selected.treatment?.seam" class="seam-controls">
        <label
          >书脊上端
          <input
            type="range"
            min="15"
            max="85"
            :value="selected.treatment.seam[0] * 100"
            :disabled="locked"
            @input="moveSeam($event, 0)"
        /></label>
        <label
          >书脊下端
          <input
            type="range"
            min="15"
            max="85"
            :value="selected.treatment.seam[1] * 100"
            :disabled="locked"
            @input="moveSeam($event, 1)"
        /></label>
        <p class="hint">先框住整张跨页，再将虚线贴合书脊。PDF 按左页、右页顺序输出。</p>
      </div>
      <div class="scan-actions">
        <ElButton size="small" :disabled="locked" @click="selected.corners = fullFrame()"
          >恢复整图</ElButton
        >
        <ElButton size="small" :disabled="locked || activeIndex === 0" @click="reorder(-1)"
          >前移</ElButton
        >
        <ElButton
          size="small"
          :disabled="locked || activeIndex === pages.length - 1"
          @click="reorder(1)"
          >后移</ElButton
        >
        <ElButton size="small" :disabled="locked" @click="removePage">移除此页</ElButton>
      </div>
      <div class="page-strip" aria-label="扫描页">
        <button
          v-for="(page, index) in pages"
          :key="page.id"
          type="button"
          :aria-pressed="page.id === active"
          @click="active = page.id"
        >
          <img :src="page.url" alt="" loading="lazy" />第 {{ index + 1 }} 页
        </button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  fullFrame,
  formatMiB,
  newKey,
  pdfPageCount,
  validCorners,
  type Point,
  type ScanPage,
  type ScanTreatment,
} from "./scan-page";

const props = defineProps<{
  locked: boolean;
  maxPageCount: number;
  maxScanBytes: number;
  maxFileBytes: number;
}>();
const pages = defineModel<ScanPage[]>({ required: true });
const emit = defineEmits<{ empty: [] }>();
const camera = ref<HTMLInputElement>();
const gallery = ref<HTMLInputElement>();
const active = ref<string>();
const invalidImages = reactive(new Set<string>());
const activeIndex = computed(() => pages.value.findIndex((page) => page.id === active.value));
const selected = computed(() => pages.value[activeIndex.value]);
const outputPages = computed(() => pdfPageCount(pages.value));
const seamPoints = computed(() => {
  const page = selected.value;
  if (!page?.treatment?.seam) return "";
  const [a, b, c, d] = page.corners;
  const [top, bottom] = page.treatment.seam;
  const interpolate = ([x, y]: Point, [right, bottom]: Point, fraction: number) =>
    [x + (right - x) * fraction, y + (bottom - y) * fraction].map((value) => value * 100).join(",");
  return interpolate(a, b, top) + " " + interpolate(d, c, bottom);
});
const cornerLabels = ["左上", "右上", "右下", "左下"];
const allowedTypes = new Set(["image/jpeg", "image/png", "image/webp"]);

function addPages(event: Event) {
  const input = event.currentTarget as HTMLInputElement;
  const files = [...(input.files || [])];
  input.value = "";
  let bytes = pages.value.reduce((total, page) => total + page.file.size, 0);
  let rejected = false;
  for (const file of files) {
    if (
      !allowedTypes.has(file.type) ||
      !file.size ||
      pdfPageCount(pages.value) >= props.maxPageCount ||
      file.size > props.maxFileBytes ||
      bytes + file.size > props.maxScanBytes
    ) {
      rejected = true;
      continue;
    }
    const id = newKey();
    pages.value.push({
      id,
      file,
      url: URL.createObjectURL(file),
      corners: fullFrame(),
      deviceAt: new Date().toISOString(),
    });
    active.value = id;
    bytes += file.size;
  }
  if (rejected)
    ElMessage.warning(
      `部分图片未添加。支持 JPEG、PNG、WebP，单页 ${formatMiB(props.maxFileBytes)}，整份 ${formatMiB(props.maxScanBytes)}，最多 ${props.maxPageCount} 页。`
    );
}

function startDrag(event: PointerEvent) {
  (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
}

const clamp = (value: number) => Math.max(0, Math.min(1, value));

function moveCorner(event: PointerEvent, corner: number) {
  const button = event.currentTarget as HTMLElement;
  const rect = button.parentElement?.getBoundingClientRect();
  const page = selected.value;
  if (!page || !rect?.width || !rect.height || !button.hasPointerCapture(event.pointerId)) return;
  page.corners[corner] = [
    clamp((event.clientX - rect.left) / rect.width),
    clamp((event.clientY - rect.top) / rect.height),
  ];
}

function nudge(event: KeyboardEvent, corner: number) {
  const direction: Record<string, Point> = {
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
  };
  const delta = direction[event.key];
  const point = selected.value?.corners[corner];
  if (!delta || !point || !selected.value) return;
  event.preventDefault();
  const [x, y] = point;
  const step = event.shiftKey ? 0.05 : 0.01;
  selected.value.corners[corner] = [clamp(x + delta[0] * step), clamp(y + delta[1] * step)];
}

function reorder(delta: number) {
  const index = activeIndex.value;
  const page = selected.value;
  if (!page) return;
  pages.value.splice(index, 1);
  pages.value.splice(index + delta, 0, page);
}

function release(page: ScanPage) {
  URL.revokeObjectURL(page.url);
  invalidImages.delete(page.id);
}

function removePage() {
  const index = activeIndex.value;
  const page = selected.value;
  if (!page) return;
  pages.value.splice(index, 1);
  release(page);
  active.value = pages.value[Math.min(index, pages.value.length - 1)]?.id;
  if (!pages.value.length) emit("empty");
}

function isValid() {
  return (
    outputPages.value <= props.maxPageCount &&
    pages.value.every((page) => !invalidImages.has(page.id) && validCorners(page.corners))
  );
}

function updateTreatment(change: Partial<ScanTreatment>) {
  const page = selected.value;
  if (!page || props.locked) return;
  const treatment = {
    shadow: false,
    rotation: 0 as ScanTreatment["rotation"],
    ...page.treatment,
    ...change,
  };
  page.treatment = treatment.shadow || treatment.rotation || treatment.seam ? treatment : undefined;
}

function setShadow(enabled: unknown) {
  updateTreatment({ shadow: enabled === true });
}
function rotate() {
  updateTreatment({
    rotation: (((selected.value?.treatment?.rotation ?? 0) + 90) %
      360) as ScanTreatment["rotation"],
  });
}
function setSplit(enabled: unknown) {
  if (enabled !== true || outputPages.value < props.maxPageCount)
    updateTreatment({ seam: enabled === true ? [0.5, 0.5] : undefined });
}
function moveSeam(event: Event, index: 0 | 1) {
  const previous = selected.value?.treatment?.seam;
  if (!previous) return;
  const seam: [number, number] = [...previous];
  seam[index] = Number((event.currentTarget as HTMLInputElement).value) / 100;
  updateTreatment({ seam });
}

watch(
  () => pages.value.map((page) => page.id),
  (ids) => {
    if (!active.value || !ids.includes(active.value)) active.value = ids[0];
  },
  { immediate: true }
);
defineExpose({ isValid });
</script>

<style scoped>
.scanner {
  display: grid;
  gap: 0.75rem;
}
.scan-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.scan-actions :deep(.el-button) {
  margin-left: 0;
}
.hint {
  margin: 0;
  color: var(--el-text-color-secondary);
}
.scan-frame {
  position: relative;
  justify-self: center;
  max-width: calc(100% - 2.5rem);
  margin: 1rem;
}
.scan-frame img {
  display: block;
  max-width: 100%;
  max-height: 58vh;
  width: auto;
  height: auto;
  image-orientation: from-image;
}
.scan-frame svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.scan-frame polygon {
  fill: #22a8b62b;
  stroke: #16baca;
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
}
.scan-frame polyline {
  fill: none;
  stroke: #ffc352;
  stroke-width: 3;
  stroke-dasharray: 5 3;
  vector-effect: non-scaling-stroke;
}
.seam-controls {
  display: grid;
  gap: 0.35rem;
}
.seam-controls label {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.corner {
  position: absolute;
  transform: translate(-50%, -50%);
  width: 36px;
  height: 36px;
  padding: 0;
  border: 2px solid white;
  border-radius: 50%;
  background: #075867;
  color: white;
  touch-action: none;
  cursor: grab;
}
.corner:focus-visible {
  outline: 3px solid var(--el-color-primary);
  outline-offset: 2px;
}
.page-strip {
  display: flex;
  gap: 0.5rem;
  overflow: auto;
}
.page-strip button {
  flex: none;
  display: grid;
  gap: 0.25rem;
  justify-items: center;
  padding: 0.25rem;
  border: 2px solid transparent;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-primary);
}
.page-strip button[aria-pressed="true"] {
  border-color: var(--el-color-primary);
}
.page-strip img {
  width: 56px;
  height: 56px;
  object-fit: contain;
}
</style>
