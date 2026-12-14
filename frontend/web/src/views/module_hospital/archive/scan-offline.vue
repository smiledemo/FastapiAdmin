<template>
  <main>
    <h1>离线扫描</h1>
    <p v-if="failure" role="alert">{{ failure }}</p>
    <template v-if="draft?.offline">
      <ElForm label-position="top">
        <ElFormItem label="扫描档案标题">
          <ElInput v-model="title" maxlength="150" :disabled="draft.locked || saving" />
        </ElFormItem>
      </ElForm>
      <ArchiveScanner
        v-model="pages"
        :locked="draft.locked || returning"
        :max-page-count="draft.offline.maxPages"
        :max-file-bytes="draft.offline.maxFileBytes"
        :max-scan-bytes="draft.offline.maxScanBytes"
      />
      <p role="status">{{ status }}</p>
      <div class="actions">
        <ElButton type="primary" :disabled="!online || conflict" :loading="returning" @click="back">
          返回工作台同步
        </ElButton>
        <ElButton :disabled="returning" @click="clearDraft">清除本机扫描</ElButton>
        <ElButton v-if="conflict" @click="restore">重新读取已保存草稿</ElButton>
      </div>
      <p v-if="!online">当前离线。重连后返回工作台，核对采集信息再上传。</p>
    </template>
  </main>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import { Auth } from "@/utils/auth/tokens";
import {
  openPreparedScanVault,
  purgeScanSession,
  scanClearedEvent,
  scanSessionId,
  ScanVaultConflict,
  type ScanVault,
} from "@/utils/scan-vault";
import ArchiveScanner from "./scanner.vue";
import { recordScanPages, restoreScanPages, type SavedScan } from "./scan-draft";
import type { ScanPage } from "./scan-page";

const draft = ref<SavedScan>();
const pages = ref<ScanPage[]>([]);
const title = ref("");
const status = ref("");
const failure = ref("");
const online = ref(navigator.onLine);
const conflict = ref(false);
const saving = ref(false);
const returning = ref(false);
let vault: ScanVault<SavedScan> | undefined;
let expiry = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let saveTimer: ReturnType<typeof setTimeout> | undefined;
let chain = Promise.resolve(true);
let generation = 0;
let loading = false;
let validating = false;
let validationTimer: ReturnType<typeof setInterval> | undefined;

function clearVisible(message: string) {
  generation++;
  clearTimeout(timer);
  clearTimeout(saveTimer);
  pages.value.forEach((page) => URL.revokeObjectURL(page.url));
  pages.value = [];
  draft.value = undefined;
  title.value = "";
  failure.value = message;
}
function checkExpiry() {
  if (expiry && Date.now() >= expiry) {
    const current = vault;
    clearVisible("离线扫描草稿已到期，请在线从工作台重新准备。");
    vault = undefined;
    void chain.then(() => current?.clear()).catch(() => {});
  }
}
function revoke() {
  vault = undefined;
  clearVisible("会话已清理，请在线从工作台重新打开离线扫描。");
}

async function restore() {
  loading = true;
  clearVisible("");
  const sequence = generation;
  try {
    await chain;
    const session = scanSessionId(Auth.getAccessToken());
    if (!session) throw new Error("Missing authenticated scan scope");
    const current = await openPreparedScanVault<SavedScan>(session);
    const saved = await current.read();
    if (sequence !== generation) return;
    if (!saved?.state.offline) throw new Error("Missing offline scan configuration");
    vault = current;
    expiry = saved.expiresAt;
    timer = setTimeout(checkExpiry, Math.max(0, expiry - Date.now()));
    draft.value = saved.state;
    title.value = saved.state.title;
    pages.value = restoreScanPages(saved.state, saved.files);
    conflict.value = false;
    status.value = "加密缓存可用";
    void verifySession();
  } catch {
    if (sequence === generation) clearVisible("请先在线从医院工作台准备此标签页的离线扫描。");
  } finally {
    loading = false;
  }
}
function save() {
  clearTimeout(saveTimer);
  saveTimer = undefined;
  checkExpiry();
  const current = vault;
  if (!current || !draft.value || conflict.value) return Promise.resolve(false);
  const sequence = generation;
  const state = JSON.parse(
    JSON.stringify({
      ...draft.value,
      title: title.value,
      pages: recordScanPages(pages.value),
    })
  ) as SavedScan;
  const files = pages.value.map((page) => page.file);
  chain = chain.then(async () => {
    if (sequence !== generation || conflict.value) return false;
    saving.value = true;
    try {
      await current.save(state, files);
      if (sequence !== generation) return false;
      status.value = "已加密暂存";
      return true;
    } catch (error) {
      if (sequence !== generation) return false;
      conflict.value = error instanceof ScanVaultConflict;
      status.value = conflict.value
        ? "另一标签页更新了此草稿。"
        : "暂存失败，请保留当前页面并重试。";
      return false;
    } finally {
      saving.value = false;
    }
  });
  return chain;
}
watch(
  [pages, title],
  () => {
    if (loading || !draft.value) return;
    clearTimeout(saveTimer);
    status.value = "等待加密暂存";
    saveTimer = setTimeout(() => void save(), 250);
  },
  { deep: true, flush: "sync" }
);

async function back() {
  const href = draft.value?.offline?.returnPath;
  if (!href || !online.value) return;
  const target = new URL(href, location.origin);
  if (target.origin !== location.origin) return;
  returning.value = true;
  try {
    if (await save()) location.assign(target.href);
  } finally {
    returning.value = false;
  }
}
async function clearDraft() {
  const confirmed = await ElMessageBox.confirm(
    "清除后，本机保留的扫描照片将无法恢复。",
    "清除本机扫描"
  ).catch(() => false);
  if (!confirmed) return;
  const current = vault;
  clearVisible("本机扫描已清除，请从工作台重新准备。");
  await chain;
  try {
    await current?.clear();
  } catch {
    failure.value = "缓存清除未确认，请使用浏览器站点数据设置清理。";
  }
}
async function verifySession() {
  if (!navigator.onLine || validating || !draft.value) return;
  const token = Auth.getAccessToken();
  const session = scanSessionId(token);
  if (!session) {
    purgeScanSession();
    return;
  }
  const base = String(import.meta.env.VITE_APP_BASE_API || "/api/v1").replace(/\/$/, "");
  validating = true;
  try {
    const response = await fetch(base + "/hospital/archives/intake-options", {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
      credentials: "omit",
      signal: AbortSignal.timeout(5000),
    });
    const denied =
      [401, 403].includes(response.status) ||
      (response.ok && (await response.json()).data?.can_create === false);
    if (denied && Auth.getAccessToken() === token) purgeScanSession(session);
  } catch {
    // A network failure leaves the encrypted draft eligible until its original expiry.
  } finally {
    validating = false;
  }
}
function connection() {
  online.value = navigator.onLine;
  if (online.value) void verifySession();
}
function leaving() {
  if (saveTimer !== undefined) void save();
}
function resume(event: PageTransitionEvent) {
  if (event.persisted) void restore();
  else checkExpiry();
}
onMounted(() => {
  for (const event of ["online", "offline"]) window.addEventListener(event, connection);
  window.addEventListener(scanClearedEvent, revoke);
  window.addEventListener("pageshow", resume);
  window.addEventListener("pagehide", leaving);
  document.addEventListener("visibilitychange", checkExpiry);
  validationTimer = setInterval(verifySession, 60_000);
  void restore();
});
onBeforeUnmount(() => {
  leaving();
  for (const event of ["online", "offline"]) window.removeEventListener(event, connection);
  window.removeEventListener(scanClearedEvent, revoke);
  window.removeEventListener("pageshow", resume);
  window.removeEventListener("pagehide", leaving);
  document.removeEventListener("visibilitychange", checkExpiry);
  clearTimeout(timer);
  clearInterval(validationTimer);
  pages.value.forEach((page) => URL.revokeObjectURL(page.url));
});
</script>

<style scoped>
main {
  margin: 0 auto;
  padding: 16px;
  max-width: 640px;
  color: #182b37;
  font:
    16px/1.5 system-ui,
    sans-serif;
}
h1 {
  font-size: 1.5rem;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.actions :deep(.el-button) {
  margin: 0;
}
</style>
