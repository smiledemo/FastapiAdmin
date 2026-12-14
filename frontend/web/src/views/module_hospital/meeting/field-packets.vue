<template>
  <section class="packets" v-loading="loading">
    <p v-if="failed" role="alert">
      材料包加载失败。<ElButton link @click="load(0, true)">重试</ElButton>
    </p>
    <ElForm v-if="options?.can_issue" label-position="top" :disabled="busy" @submit.prevent="issue">
      <ElFormItem label="冻结材料版本">
        <div class="actions">
          <ElSelect
            v-model="dossierId"
            placeholder="选择冻结版本"
            filterable
            @change="selectVersion"
          >
            <ElOption
              v-for="row in options.versions"
              :key="row.id"
              :value="row.id"
              :label="`第 ${row.round_number} 轮 · 修订 ${row.revision}`"
            />
          </ElSelect>
          <ElButton v-if="options.has_more" @click="loadOptions(true)">加载更多版本</ElButton>
        </div>
      </ElFormItem>
      <ElFormItem label="领取人">
        <ElSelect v-model="recipientId" placeholder="选择一位参会人" filterable>
          <ElOption
            v-for="row in options.members"
            :key="row.id"
            :value="row.id"
            :label="row.name"
          />
        </ElSelect>
      </ElFormItem>
      <ElFormItem v-if="dossierId" label="材料档案版本">
        <p v-if="!sources.length && !sourcesLoading">当前没有可签发的普通密级档案。</p>
        <ElSelect
          v-else
          v-model="sourceIds"
          multiple
          filterable
          :multiple-limit="10"
          :loading="sourcesLoading"
          placeholder="最多选择 10 份"
        >
          <ElOption
            v-for="row in sources"
            :key="row.id"
            :value="row.id"
            :label="`${row.title} · 第 ${row.version_no} 版`"
          />
        </ElSelect>
        <ElButton v-if="moreSources" link @click="loadSources(true)">加载更多材料</ElButton>
      </ElFormItem>
      <ElFormItem label="领取时限（小时）">
        <ElInputNumber v-model="hours" :min="1" :max="72" :precision="0" />
      </ElFormItem>
      <ElFormItem label="使用范围及签发依据">
        <ElInput v-model.trim="reason" maxlength="250" type="textarea" />
      </ElFormItem>
      <ElCheckbox v-model="desensitized" class="confirmation"
        >我已核对所选完整文件，材料已脱敏且适合离线发放。</ElCheckbox
      >
      <p>领取人须有项目调阅及所选档案下载权限。领取后请按时使用并确认清理副本。</p>
      <ElButton type="primary" native-type="submit" :disabled="!canSubmit" :loading="busy"
        >签发材料包</ElButton
      >
    </ElForm>
    <p v-if="options && !options.can_issue">会议排定或进行中可签发。</p>
    <h4>签发记录</h4>
    <p v-if="!rows.length && !loading && !failed">暂无签发记录。</p>
    <ul>
      <li v-for="row in rows" :key="row.id">
        <strong
          >材料包 #{{ row.id }} ·
          {{
            options?.members.find((person) => person.id === row.recipient_id)?.name ||
            "人员 #" + row.recipient_id
          }}</strong
        >
        <p>
          冻结版本 #{{ row.dossier_id }} · {{ row.source_ids?.length }} 份 · 领取至
          {{ dateTime(row.expires_at) }}
        </p>
        <p v-if="row.claim_count">
          已领取 {{ row.claim_count }} 次 · 最近 {{ dateTime(row.last_claimed_at!) }}
        </p>
        <p v-else>尚未领取</p>
        <p v-if="row.cleaned_at">已确认清理 {{ dateTime(row.cleaned_at) }}</p>
        <p v-if="row.revoked_at">已撤回 {{ dateTime(row.revoked_at) }}</p>
        <ElButton
          v-if="!row.revoked_at && !row.cleaned_at"
          link
          type="danger"
          :disabled="busy"
          @click="revoke(row)"
          >撤回发放</ElButton
        >
      </li>
    </ul>
    <div class="actions">
      <ElButton :disabled="busy || loading" @click="load(offset, true)">刷新</ElButton>
      <ElButton v-if="offset" :disabled="busy || loading" @click="load(offset - 50)"
        >上一页</ElButton
      >
      <ElButton v-if="more" :disabled="busy || loading" @click="load(offset + 50)">下一页</ElButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import { actionReason } from "../assessment/review-ui";
import type { Packet, Page } from "./field-types";

type Version = { id: number; revision: number; round_id: number; round_number: number };
type Source = { id: number; title: string; version_no: number };
type Options = {
  versions: Version[];
  members: { id: number; name: string }[];
  can_issue: boolean;
  has_more: boolean;
};

const props = defineProps<{ meetingId: number }>();
const path = "/meetings/" + props.meetingId + "/field-packets";
const options = ref<Options>();
const rows = ref<Packet[]>([]);
const offset = ref(0);
const more = ref(false);
const dossierId = ref<number>();
const recipientId = ref<number>();
const sourceIds = ref<number[]>([]);
const sources = ref<Source[]>([]);
const sourcesLoading = ref(false);
const moreSources = ref(false);
const hours = ref<number>(24);
const reason = ref("");
const desensitized = ref(false);
const loading = ref(false);
const busy = ref(false);
const failed = ref(false);
const canSubmit = computed(
  () =>
    dossierId.value &&
    recipientId.value &&
    sourceIds.value.length &&
    hours.value &&
    reason.value.trim() &&
    desensitized.value
);
let fingerprint = "";
let key = newKey();
let sourceRequest = 0;

function dateTime(value: string) {
  return new Date(value).toLocaleString();
}

async function loadOptions(append = false) {
  const previous = append ? options.value?.versions || [] : [];
  try {
    const page = await api<Options>(path + "/versions", {
      params: { after: previous.at(-1)?.id || 0 },
    });
    options.value = { ...page, versions: [...previous, ...page.versions] };
  } catch {
    options.value = undefined;
  }
}

async function load(start: number, refreshOptions = false) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    const page = await api<Page<Packet>>(path, { params: { offset: start } });
    rows.value = page.items;
    offset.value = start;
    more.value = page.has_more;
    if (refreshOptions) await loadOptions();
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function loadSources(append = false) {
  const version = options.value?.versions.find((row) => row.id === dossierId.value);
  if (!version) return;
  const current = ++sourceRequest;
  const previous = append ? sources.value : [];
  sourcesLoading.value = true;
  moreSources.value = false;
  try {
    const page = await api<Page<Source>>(path + "/sources", {
      params: {
        round_id: version.round_id,
        dossier_id: version.id,
        after: previous.at(-1)?.id || 0,
      },
    });
    if (current !== sourceRequest) return;
    sources.value = [...previous, ...page.items];
    moreSources.value = page.has_more;
  } catch {
    // The request client presents server errors.
  } finally {
    if (current === sourceRequest) sourcesLoading.value = false;
  }
}

function selectVersion() {
  sourceIds.value = [];
  sources.value = [];
  desensitized.value = false;
  void loadSources();
}

async function issue() {
  const version = options.value?.versions.find((row) => row.id === dossierId.value);
  if (!version || !canSubmit.value || busy.value) return;
  const data = {
    round_id: version.round_id,
    dossier_id: version.id,
    recipient_id: recipientId.value,
    source_ids: sourceIds.value,
    hours: hours.value,
    reason: reason.value,
    desensitized: true,
  };
  const body = JSON.stringify(data);
  if (body !== fingerprint) key = newKey();
  fingerprint = body;
  busy.value = true;
  try {
    await api(path, { method: "post", data, headers: { "Idempotency-Key": key } });
    sourceIds.value = [];
    reason.value = "";
    desensitized.value = false;
    fingerprint = "";
    await load(0);
  } catch {
    // Retain the form and idempotency key for retry.
  } finally {
    busy.value = false;
  }
}

async function revoke(row: Packet) {
  const text = await actionReason("撤回发放", "填写撤回原因，已领取的副本仍需回收清理", 250);
  if (!text || busy.value) return;
  busy.value = true;
  try {
    await api(path + "/" + row.id + "/revoke", { method: "post", data: { reason: text } });
    await load(offset.value);
  } catch {
    // The request client presents server errors.
  } finally {
    busy.value = false;
  }
}

onMounted(() => void load(0, true));
</script>

<style scoped>
.packets ul {
  list-style: none;
  padding: 0;
}
.packets li {
  padding: 0.6rem 0;
  border-bottom: 1px solid var(--el-border-color-light);
  overflow-wrap: anywhere;
}
.packets p {
  margin: 0.4rem 0;
}
.packets :deep(.el-select) {
  width: min(100%, 32rem);
}
.confirmation {
  height: auto;
  white-space: normal;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  width: 100%;
}
.actions :deep(.el-button) {
  margin: 0;
}
</style>
