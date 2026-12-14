<template>
  <div class="people">
    <ElSelect
      v-model="selected"
      filterable
      remote
      :remote-method="search"
      :loading="loading"
      placeholder="搜索姓名或账号"
    >
      <ElOption
        v-for="row in people"
        :key="row.id"
        :value="row.id"
        :label="`${row.name || row.username}（${row.username}）`"
      />
    </ElSelect>
    <ElButton v-if="after" link :disabled="loading" @click="load(after)">更多人员</ElButton>
  </div>
</template>
<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import type { Named } from "./types";
const props = defineProps<{ path: string }>();
const selected = defineModel<number>();
type Person = Named & { username: string };
const people = ref<Person[]>([]);
const after = ref<number | null>(null);
const keyword = ref("");
const loading = ref(false);
let generation = 0;
async function load(start = 0) {
  const request = ++generation;
  loading.value = true;
  try {
    const result = await api<{ items: Person[]; after: number | null }>(props.path + "/people", {
      params: { after: start, keyword: keyword.value.trim() },
    });
    if (request !== generation) return;
    const chosen = people.value.filter((item) => item.id === selected.value);
    const combined = [...(start ? people.value : chosen), ...result.items];
    people.value = Array.from(new Map(combined.map((item) => [item.id, item])).values());
    after.value = result.after;
  } catch {
    if (request === generation) after.value = null;
  } finally {
    if (request === generation) loading.value = false;
  }
}
function search(text: string) {
  keyword.value = text;
  void load();
}
onMounted(() => void load());
</script>
<style scoped>
.people {
  width: 100%;
}
</style>
