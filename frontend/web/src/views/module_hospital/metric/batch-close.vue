<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="save">
    <template v-if="mode === 'seal'">
      <p v-if="failed" role="alert">
        计算记录加载失败。<ElButton link @click="load()">重试</ElButton>
      </p>
      <p v-else-if="!options.length && !loading">请先完成本批次的原口径计算。</p>
      <ElFormItem label="封账绑定运行">
        <ElSelect v-model="runId" :loading="loading" style="width: 100%">
          <ElOption
            v-for="item in options"
            :key="item.id"
            :value="item.id"
            :label="'运行 #' + item.id + ' · ' + new Date(item.finished_at).toLocaleString()"
          />
        </ElSelect>
        <ElButton v-if="more" link :disabled="loading" @click="load(true)">更多运行</ElButton>
      </ElFormItem>
    </template>
    <template v-else>
      <p>原数据截止日 {{ batch.cutoff }}</p>
      <ElFormItem label="补报数据截止日"><ElInput v-model="cutoff" type="date" /></ElFormItem>
      <p v-if="cutoff && cutoff <= batch.cutoff" role="alert">补报截止日须晚于原截止日。</p>
    </template>
    <ElFormItem :label="mode === 'seal' ? '封账说明' : '补报原因及依据'">
      <ElInput v-model.trim="reason" type="textarea" maxlength="600" />
    </ElFormItem>
    <ElButton type="primary" native-type="submit" :loading="saving" :disabled="!ready">{{
      mode === "seal" ? "确认封账" : "建立补报批次"
    }}</ElButton>
  </ElForm>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import type { BatchDetail } from "./batch-types";
import type { Page } from "./types";
type ClosedRun = { id: number; finished_at: string };
const props = defineProps<{ path: string; batch: BatchDetail; mode: "seal" | "late" }>();
const emit = defineEmits<{ saved: [number] }>();
const path = props.path + "/" + props.batch.id;
const options = ref<ClosedRun[]>([]);
const runId = ref<number>();
const cutoff = ref("");
const reason = ref("");
const saving = ref(false);
const loading = ref(false);
const failed = ref(false);
const more = ref(false);
const ready = computed(
  () => reason.value && (props.mode === "seal" ? !!runId.value : cutoff.value > props.batch.cutoff)
);
let key = newKey();
let identity = "";

async function load(append = false) {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    const page = await api<Page<ClosedRun>>(path + "/seal-options", {
      params: { offset: append ? options.value.length : 0 },
    });
    options.value = append ? options.value.concat(page.items) : page.items;
    more.value = page.has_more;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (!ready.value || saving.value) return;
  const sealing = props.mode === "seal";
  const data = sealing
    ? { reason: reason.value, run_id: runId.value, revision: props.batch.revision }
    : { reason: reason.value, cutoff: cutoff.value };
  const next = JSON.stringify(data);
  if (next !== identity) key = newKey();
  identity = next;
  saving.value = true;
  try {
    const result = await api<{ id: number }>(path + (sealing ? "/seal" : "/correction"), {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    emit("saved", result.id);
  } catch {
    // The request client displays the current batch validation error.
  } finally {
    saving.value = false;
  }
}
onMounted(() => {
  if (props.mode === "seal") void load();
});
</script>
