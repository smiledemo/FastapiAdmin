<template>
  <section v-loading="busy" class="history">
    <ElButton v-if="page?.can_replay" type="primary" :disabled="busy" @click="replay">
      按原版本重算
    </ElButton>
    <p v-if="failed" role="alert">
      历史复现请求未完成。<ElButton link @click="load(offset)">刷新记录</ElButton>
    </p>
    <p v-if="page && !page.items.length">暂无历史复现记录。</p>
    <ul v-if="page?.items.length">
      <li v-for="run in page.items" :key="run.id">
        <strong>运行 #{{ run.id }} · {{ labels[run.evidence.conversion.status] }}</strong>
        <p>{{ formatTime(run.created_at) }} · {{ run.evidence.reason }}</p>
        <p v-if="run.evidence.conversion.reason">{{ run.evidence.conversion.reason }}</p>
        <p>
          原发布组合 #{{ run.evidence.warehouse.bundle_id }} · 原中间库 #{{
            run.evidence.warehouse.id
          }}
          · 报送原件{{ run.evidence.package_verified ? "已核验" : "无法核验" }}
        </p>
        <p v-for="receipt in run.evidence.receipts" :key="receipt.id">
          {{ receipt.kind === "acceptance" ? "接收回执" : "最终反馈" }} #{{ receipt.id }} ·
          {{ receipt.verified ? "已核验" : "无法核验" }}
        </p>
        <p>
          {{
            run.evidence.province_limit === "reimport_details"
              ? "省端明细需重新导入后核对。"
              : "缺少可核验的省端最终处理回执，仅复现院端。"
          }}
        </p>
        <details>
          <summary>复现摘要</summary>
          <p>原中间库 SHA-256 {{ run.evidence.warehouse.output_sha256 }}</p>
          <p v-if="run.evidence.conversion.output_sha256">
            重算输出 SHA-256 {{ run.evidence.conversion.output_sha256 }}
          </p>
          <p>复现证据 SHA-256 {{ run.sha256 }}</p>
        </details>
      </li>
    </ul>
    <div v-if="offset || page?.has_more">
      <ElButton :disabled="busy || !offset" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="busy || !page?.has_more" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { actionReason } from "../assessment/review-ui";
import { api, newKey } from "../archive/intake";

type Status = "matched" | "different" | "limited";
type Run = {
  id: number;
  created_at: string;
  sha256: string;
  evidence: {
    reason: string;
    warehouse: { id: number; bundle_id: number; output_sha256: string };
    package_verified: boolean;
    receipts: { id: number; kind: string; verified: boolean }[];
    province_limit: string;
    conversion: { status: Status; reason?: string; output_sha256?: string };
  };
};
type Page = { items: Run[]; can_replay: boolean; has_more: boolean };
const props = defineProps<{ batchId: number }>();
const path = "/integration/standard-submissions/" + props.batchId + "/historical-runs";
const page = ref<Page>();
const offset = ref(0);
const busy = ref(false);
const failed = ref(false);
const labels: Record<Status, string> = {
  matched: "院端重算一致",
  different: "院端重算有差异",
  limited: "院端重算受限",
};
let pending: { reason: string; key: string } | undefined;

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" });
}

async function read(start: number) {
  page.value = await api<Page>(path, { params: { offset: start } });
  offset.value = start;
}

async function perform(task: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  failed.value = false;
  try {
    await task();
  } catch {
    failed.value = true;
  } finally {
    busy.value = false;
  }
}

function load(start: number) {
  return perform(() => read(start));
}

function replay() {
  return perform(async () => {
    const reason = await actionReason("按原版本重算", "填写历史复现原因", 250);
    if (!reason) return;
    if (pending?.reason !== reason) pending = { reason, key: newKey() };
    await api(path, {
      method: "post",
      data: { reason },
      headers: { "Idempotency-Key": pending.key },
      timeout: 90_000,
    });
    pending = undefined;
    await read(0);
  });
}

onMounted(() => load(0));
</script>

<style scoped>
.history {
  margin-top: 12px;
  overflow-wrap: anywhere;
}
</style>
