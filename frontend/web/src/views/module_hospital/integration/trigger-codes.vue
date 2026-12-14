<template>
  <ElSelect
    v-if="!versionId"
    v-model="values"
    multiple
    filterable
    allow-create
    default-first-option
    :multiple-limit="100"
    placeholder="输入编码后回车添加"
  />
  <template v-else>
    <ElSelect
      v-model="values"
      multiple
      filterable
      remote
      :remote-method="search"
      :loading="loading"
      :multiple-limit="100"
      placeholder="按编码或名称搜索"
      :reserve-keyword="false"
    >
      <ElOption
        v-for="e in entries"
        :key="e.code"
        :value="e.code"
        :label="e.code + ' · ' + e.title + (e.status === 'retired' ? '（停用）' : '')"
        :disabled="e.status === 'retired'"
      />
    </ElSelect>
    <span v-if="failed" role="alert"
      >无法读取绑定版本。<ElButton link @click="search(query)">重试</ElButton></span
    >
    <ElButton v-if="more" link :loading="loading" @click="load(entries.length)"
      >加载更多编码</ElButton
    >
  </template>
</template>
<script setup lang="ts">
import { ref, watch } from "vue";
import { api } from "../archive/intake";
import { root, type Entry } from "./standard-form";
const props = defineProps<{ codeSetId?: number; versionId?: number }>();
const values = defineModel<string[]>({ required: true });
const entries = ref<Entry[]>([]),
  query = ref(""),
  loading = ref(false),
  failed = ref(false),
  more = ref(false);
let request = 0;
function search(keyword: string) {
  query.value = keyword;
  entries.value = [];
  more.value = false;
  return load(0);
}
async function load(offset: number) {
  const token = ++request;
  failed.value = false;
  loading.value = false;
  if (!props.versionId) return;
  if (!props.codeSetId) {
    failed.value = true;
    return;
  }
  loading.value = true;
  try {
    const data = await api<{ items: Entry[]; has_more: boolean }>(
      root + "code-sets/" + props.codeSetId + "/versions/" + props.versionId + "/entries",
      { params: { keyword: query.value, offset } }
    );
    if (token !== request) return;
    entries.value = entries.value.concat(data.items);
    more.value = data.has_more;
  } catch {
    if (token === request) failed.value = true;
  } finally {
    if (token === request) loading.value = false;
  }
}
watch(
  () => [props.codeSetId, props.versionId],
  () => search(""),
  { immediate: true }
);
</script>
