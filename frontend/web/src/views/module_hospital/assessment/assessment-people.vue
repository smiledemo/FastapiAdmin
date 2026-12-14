<template>
  <div class="person-picker">
    <ElSelect
      v-model="selected"
      filterable
      remote
      :remote-method="search"
      :loading="loading"
      clearable
      placeholder="搜索姓名或账号"
      @change="selectPerson"
    >
      <ElOption
        v-for="person in people"
        :key="person.id"
        :label="person.name + (person.username ? '（' + person.username + '）' : '')"
        :value="person.id"
      />
    </ElSelect>
    <ElButton v-if="after !== null" link :disabled="loading" @click="load(after)"
      >更多人员</ElButton
    >
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../archive/intake";
import type { Person } from "./types";
const props = defineProps<{ path: string }>();
const emit = defineEmits<{ person: [Person | undefined] }>();
const selected = defineModel<number>();
const people = ref<Person[]>([]);
const after = ref<number | null>(null);
const loading = ref(false);
let keyword = "";
let sequence = 0;
function search(value: string) {
  keyword = value.trim();
  void load(0);
}
function selectPerson(id: number | undefined) {
  emit("person", people.value.find((person) => person.id === id));
}
async function load(cursor: number) {
  const request = ++sequence;
  loading.value = true;
  try {
    const result = await api<{ items: Person[]; after: number | null }>(props.path, {
      params: { after: cursor, keyword },
    });
    if (request !== sequence) return;
    const retained = cursor
      ? people.value
      : people.value.filter((person) => person.id === selected.value);
    people.value = [
      ...new Map([...retained, ...result.items].map((person) => [person.id, person])).values(),
    ];
    after.value = result.after;
  } catch {
    // Errors also appear in the shared request client.
  } finally {
    if (request === sequence) loading.value = false;
  }
}
onMounted(() => void load(0));
</script>

<style scoped>
.person-picker {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
  width: 100%;
}
.person-picker :deep(.el-select) {
  flex: 1;
  min-width: 12rem;
}
</style>
