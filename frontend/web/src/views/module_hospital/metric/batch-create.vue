<template>
  <ElForm label-position="top" :disabled="saving || loading" @submit.prevent="create">
    <p v-if="failed" role="alert">批次资料加载失败。<ElButton link @click="load">重试</ElButton></p>
    <template v-if="version && organisations">
      <p>固定使用第 {{ version.number }} 版口径。</p>
      <div class="fields">
        <ElFormItem label="统计周期">
          <ElSelect v-model="period"
            ><ElOption
              v-for="item in version.formula.periods"
              :key="item"
              :value="item"
              :label="periods[item]"
          /></ElSelect>
        </ElFormItem>
        <ElFormItem label="周期起始日"><ElInput v-model="start" type="date" /></ElFormItem>
        <ElFormItem label="数据截止日"><ElInput v-model="cutoff" type="date" /></ElFormItem>
      </div>
      <ElFormItem label="批次说明"
        ><ElInput v-model.trim="reason" type="textarea" maxlength="600"
      /></ElFormItem>
      <h4>填报分工</h4>
      <div v-for="(row, index) in assignments" :key="row.key" class="scope">
        <div class="fields">
          <ElFormItem v-if="usesCampus" label="院区">
            <ElSelect v-model="row.campus_id" filterable
              ><ElOption
                v-for="item in organisations.campuses"
                :key="item.id"
                :value="item.id"
                :label="item.name"
            /></ElSelect>
          </ElFormItem>
          <ElFormItem v-if="usesDepartment" label="科室">
            <ElSelect v-model="row.department_id" filterable
              ><ElOption
                v-for="item in organisations.departments"
                :key="item.id"
                :value="item.id"
                :label="item.name"
            /></ElSelect>
          </ElFormItem>
          <ElFormItem label="填报人"
            ><BatchPerson v-model="row.assignee_id" :path="path"
          /></ElFormItem>
        </div>
        <ElButton
          v-if="assignments.length > 1"
          type="danger"
          link
          @click="assignments.splice(index, 1)"
          >移除分工</ElButton
        >
      </div>
      <ElButton
        v-if="usesCampus || usesDepartment"
        :disabled="assignments.length >= 100"
        @click="assignments.push({ key: newKey() })"
        >添加分工</ElButton
      >
      <p v-if="invalid" role="alert">{{ invalid }}</p>
      <ElButton type="primary" native-type="submit" :loading="saving">建立批次</ElButton>
    </template>
  </ElForm>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, newKey } from "../archive/intake";
import BatchPerson from "./batch-person.vue";
import { periods, type Named, type VersionDetail } from "./types";
import type { Assignment } from "./batch-types";
const props = defineProps<{ path: string; versionId: number }>();
const emit = defineEmits<{ created: [number] }>();
const version = ref<VersionDetail>();
const organisations = ref<{ campuses: Named[]; departments: Named[] }>();
const usesCampus = computed(() => version.value?.formula.dimensions.includes("campus"));
const usesDepartment = computed(() => version.value?.formula.dimensions.includes("department"));
const assignments = ref<(Assignment & { key: string })[]>([{ key: newKey() }]);
const period = ref("");
const start = ref("");
const cutoff = ref("");
const reason = ref("");
const saving = ref(false);
const loading = ref(false);
const failed = ref(false);
const invalid = ref("");
let key = newKey();
let fingerprint = "";
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    const [rule, org] = await Promise.all([
      api<VersionDetail>(props.path.replace(/\/batches$/, "") + "/versions/" + props.versionId),
      api<{ campuses: Named[]; departments: Named[] }>(props.path + "/organisations"),
    ]);
    version.value = rule;
    organisations.value = org;
    period.value = rule.formula.periods[0] || "";
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
async function create() {
  if (saving.value) return;
  invalid.value = "";
  if (
    !reason.value ||
    !start.value ||
    !cutoff.value ||
    assignments.value.some(
      (row) =>
        !row.assignee_id ||
        (usesCampus.value && !row.campus_id) ||
        (usesDepartment.value && !row.department_id)
    )
  ) {
    invalid.value = "请补齐统计日期、说明和分工。";
    return;
  }
  const data = {
    version_id: props.versionId,
    period: period.value,
    starts_on: start.value,
    cutoff: cutoff.value,
    reason: reason.value,
    assignments: assignments.value.map(({ campus_id, department_id, assignee_id }) => ({
      campus_id,
      department_id,
      assignee_id,
    })),
  };
  const next = JSON.stringify(data);
  if (next !== fingerprint) key = newKey();
  fingerprint = next;
  saving.value = true;
  try {
    const result = await api<{ id: number }>(props.path, {
      method: "post",
      data,
      headers: { "Idempotency-Key": key },
    });
    emit("created", result.id);
  } catch {
    // Keep the form and idempotency key for a retry.
  } finally {
    saving.value = false;
  }
}
onMounted(() => void load());
</script>
<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
  gap: 0 0.7rem;
}
.scope {
  border-bottom: 1px solid var(--el-border-color-light);
  padding: 0.4rem 0;
  margin-bottom: 0.6rem;
}
</style>
