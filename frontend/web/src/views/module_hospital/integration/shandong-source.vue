<template>
  <details @toggle="load">
    <summary>山东省 2026 版来源目录 · 查字段与值域</summary>
    <p v-if="loading">正在读取来源目录…</p>
    <p v-if="failed" role="alert">
      目录不可用，请检查来源文件部署和台账权限，收起后重新展开可重试。
    </p>
    <template v-if="catalog">
      <p>
        {{ catalog.document.file }} · {{ catalog.tables.length }} 张表 ·
        {{ catalog.counts.fields }} 个字段 ·
        {{ catalog.value_sets.length }} 份值域文件。仅供复核，尚未登记的字段不能直接参与转换。
      </p>
      <ElInput
        v-model.trim="query"
        clearable
        placeholder="跨表查找字段、表名或值域，例如 护理等级"
      />
      <p>匹配 {{ matches.length }} 张表</p>
      <ElSelect
        v-if="matches.length"
        :model-value="current?.table"
        filterable
        @change="(v) => (chosen = v)"
      >
        <ElOption
          v-for="t in matches"
          :key="t.table"
          :value="t.table"
          :label="t.table + ' · ' + t.fields.length + ' 项'"
        />
      </ElSelect>
      <template v-if="current">
        <p v-for="(key, i) in current.keys" :key="i">
          主键 {{ key.主键 }}
          <span v-if="key.外键">
            · 外键 {{ key.外键 }} → {{ key.主表名 }}.{{ key.关联主表键 }}</span
          >
        </p>
        <ElTable :data="current.fields" max-height="425">
          <ElTableColumn prop="标识符" label="字段" min-width="160" />
          <ElTableColumn prop="名称" label="名称" min-width="120" />
          <ElTableColumn label="类型 / 长度"
            ><template #default="{ row }"
              >{{ row.数据类型 || "需核实" }} {{ row.数据长度 }}</template
            ></ElTableColumn
          >
          <ElTableColumn prop="填报要求" label="填报" />
          <ElTableColumn prop="值域代码" label="值域" min-width="150" />
          <ElTableColumn prop="说明" label="原文说明" min-width="200" />
        </ElTable>
      </template>
      <details>
        <summary>匹配的值域文件及摘要（{{ files.length }}）</summary>
        <p v-for="file in files" :key="file.file">{{ file.file }} · {{ file.sha256 }}</p>
      </details>
    </template>
  </details>
</template>
<script setup lang="ts">
import { computed, ref, shallowRef } from "vue";
import { api } from "../archive/intake";
type Source = {
  document: { file: string };
  counts: { fields: number };
  tables: {
    table: string;
    keys: Record<string, string>[];
    fields: Record<string, string | number>[];
  }[];
  value_sets: { file: string; sha256: string }[];
};
const catalog = shallowRef<Source>();
const loading = ref(false),
  failed = ref(false),
  query = ref(""),
  chosen = ref("");
const match = (s: string) => s.toLowerCase().includes(query.value.toLowerCase());
const matches = computed(
  () =>
    catalog.value?.tables
      .map((t) =>
        match(t.table)
          ? t
          : { ...t, fields: t.fields.filter((f) => match(Object.values(f).join(" "))) }
      )
      .filter((t) => t.fields.length) ?? []
);
const current = computed(
  () => matches.value.find((t) => t.table === chosen.value) ?? matches.value[0]
);
const files = computed(() => catalog.value?.value_sets.filter((f) => match(f.file)) ?? []);
async function load(event: Event) {
  if (!(event.target as HTMLDetailsElement).open || loading.value || catalog.value) return;
  loading.value = true;
  failed.value = false;
  try {
    catalog.value = await api<Source>("/integration/standard-datasets/sources/shandong-2026");
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
</script>
