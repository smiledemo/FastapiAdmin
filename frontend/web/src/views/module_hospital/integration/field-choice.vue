<template>
  <ElSelect v-if="options?.length" v-model="field" :placeholder="placeholder" filterable>
    <ElOption
      v-for="o in options"
      :key="o.key"
      :value="o.key"
      :label="o.title ? o.title + ' · ' + o.key : o.key"
    />
  </ElSelect>
  <ElInput v-else v-model.trim="field" :placeholder="placeholder" />
</template>
<script setup lang="ts">
defineProps<{ options?: { key: string; title?: string }[]; placeholder: string }>();
const field = defineModel<string>();
</script>
