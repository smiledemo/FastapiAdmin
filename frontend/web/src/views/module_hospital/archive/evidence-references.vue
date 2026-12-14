<template>
  <section v-loading="loading" class="evidence">
    <div class="actions">
      <ElButton v-if="page?.can_create" type="primary" @click="pickerOpen = true"
        >选择证据</ElButton
      >
      <ElButton :disabled="saving" @click="load(offset)">刷新</ElButton>
      <ElSelect
        v-if="page?.revisions.length"
        v-model="revision"
        aria-label="目标修订"
        class="revision"
        @change="load(0)"
      >
        <ElOption label="当前证据" value="" />
        <ElOption
          v-for="value in page.revisions"
          :key="value"
          :value="value"
          :label="'修订 ' + value"
        />
      </ElSelect>
    </div>
    <ElForm v-if="selected && page?.can_create" label-position="top" @submit.prevent="create">
      <p>
        {{ selected.title }} · 第 {{ selected.version_no }} 版{{
          selected.page_label ? " · " + selected.page_label : ""
        }}
      </p>
      <ElFormItem label="引用理由">
        <ElInput v-model="reason" type="textarea" :maxlength="250" show-word-limit />
      </ElFormItem>
      <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!reason.trim()"
        >提交候选引用</ElButton
      >
      <ElButton :disabled="saving" @click="selected = undefined">取消</ElButton>
    </ElForm>
    <p v-if="failed" role="alert">证据引用加载失败，可刷新重试。</p>
    <p v-else-if="page && !page.items.length">该修订暂无证据引用。</p>
    <ul v-else-if="page?.items.length" class="entries">
      <li v-for="item in page.items" :key="item.id">
        <div class="actions">
          <strong v-if="item.source"
            >{{ item.source.title }} · 第 {{ item.source.version_no }} 版</strong
          >
          <strong v-else>证据来源当前不可访问</strong>
          <ElTag size="small" type="info">{{ labels[item.status] }}</ElTag>
        </div>
        <p v-if="item.source">
          审批 #{{ item.source.approval_id
          }}{{
            item.source.location
              ? " · " +
                item.source.location.page_label +
                " · 校对修订 " +
                item.source.location.review_revision
              : ""
          }}
        </p>
        <p v-if="item.reason">{{ item.reason }}</p>
        <div class="actions">
          <ElButton
            v-if="item.source"
            link
            type="primary"
            @click="emit('open', item.source.version_id)"
            >打开来源版本</ElButton
          >
          <template v-if="item.can_review">
            <ElButton link type="primary" :disabled="saving" @click="review(item, 'confirm')"
              >确认引用</ElButton
            >
            <ElButton link :disabled="saving" @click="review(item, 'discard')">舍弃</ElButton>
          </template>
        </div>
      </li>
    </ul>
    <div v-if="offset || page?.has_more" class="actions">
      <ElButton :disabled="!offset || saving" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="!page?.has_more || saving" @click="load(offset + 50)">下一页</ElButton>
    </div>
    <EvidencePicker v-model="pickerOpen" @select="choose" />
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, newKey } from "./intake";
import EvidencePicker from "./evidence-picker.vue";
import type { EvidenceSource } from "./search-types";

type Status = "candidate" | "confirmed" | "discarded";
type Reference = {
  id: number;
  target_revision: number;
  status: Status;
  reason: string | null;
  can_review: boolean;
  source:
    | (EvidenceSource & {
        approval_id: number;
        location: { page_label: string; review_revision: number } | null;
      })
    | null;
};
type Page = {
  items: Reference[];
  has_more: boolean;
  target_revision: number;
  can_create: boolean;
  revisions: number[];
};

const props = defineProps<{ targetId: number }>();
const emit = defineEmits<{ open: [versionId: number] }>();
const labels: Record<Status, string> = {
  candidate: "待确认",
  confirmed: "已确认",
  discarded: "已舍弃",
};
const pickerOpen = ref(false);
const selected = ref<EvidenceSource>();
let selectedRevision: number | undefined;
const reason = ref("");
const page = ref<Page>();
const revision = ref<number | "">("");
const offset = ref(0);
const loading = ref(false);
const failed = ref(false);
const saving = ref(false);
let lastLoad = 0;
let pending: { payload: string; key: string } | undefined;

async function load(start: number) {
  const request = ++lastLoad;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page>("/evidence-references", {
      params: {
        target_kind: "archive",
        target_id: props.targetId,
        target_revision: revision.value === "" ? undefined : revision.value,
        offset: start,
      },
    });
    if (request !== lastLoad) return;
    if (!result.can_create || result.target_revision !== selectedRevision)
      selected.value = undefined;
    page.value = result;
    offset.value = start;
  } catch {
    if (request !== lastLoad) return;
    page.value = undefined;
    failed.value = true;
  } finally {
    if (request === lastLoad) loading.value = false;
  }
}

function choose(source: EvidenceSource) {
  selectedRevision = page.value?.target_revision;
  selected.value = source;
  reason.value = "";
  pending = undefined;
}

async function create() {
  if (
    saving.value ||
    loading.value ||
    !selected.value ||
    !page.value?.can_create ||
    page.value.target_revision !== selectedRevision ||
    !reason.value.trim()
  )
    return;
  const data = {
    target_kind: "archive",
    target_id: props.targetId,
    target_revision: page.value.target_revision,
    source_version_id: selected.value.version_id,
    chunk_key: selected.value.chunk_key,
    reason: reason.value.trim(),
  };
  const payload = JSON.stringify(data);
  if (!pending || pending.payload !== payload) pending = { payload, key: newKey() };
  saving.value = true;
  try {
    await api("/evidence-references", {
      method: "post",
      data,
      headers: { "Idempotency-Key": pending.key },
    });
    selected.value = undefined;
  } catch {
    // The request client displays the error.
  } finally {
    await load(0);
    saving.value = false;
  }
}

async function review(item: Reference, decision: "confirm" | "discard") {
  if (saving.value || loading.value) return;
  saving.value = true;
  try {
    await api(`/evidence-references/${item.id}/confirm`, {
      method: "post",
      data: { decision, target_revision: item.target_revision },
    });
  } catch {
    // The request client displays the error.
  } finally {
    await load(offset.value);
    saving.value = false;
  }
}

onMounted(() => void load(0));
</script>

<style scoped>
.evidence,
.entries {
  display: grid;
  gap: 0.75rem;
}
.entries {
  padding: 0;
  margin: 0;
  list-style: none;
}
.entries li {
  padding-bottom: 0.65rem;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--el-border-color-light);
}
.entries p {
  margin: 0.3rem 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.revision {
  width: 8.5rem;
}
</style>
