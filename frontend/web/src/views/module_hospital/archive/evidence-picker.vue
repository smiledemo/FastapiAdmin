<template>
  <ElDialog
    v-model="open"
    title="选择档案证据"
    width="min(94vw, 850px)"
    append-to-body
    destroy-on-close
  >
    <ArchiveSearch v-if="open" selectable @select="select" />
  </ElDialog>
</template>

<script setup lang="ts">
import ArchiveSearch from "./search.vue";
import type { EvidenceSource } from "./search-types";

const open = defineModel<boolean>({ required: true });
const emit = defineEmits<{ select: [source: EvidenceSource] }>();

function select(source: EvidenceSource) {
  open.value = false;
  emit("select", source);
}
</script>
