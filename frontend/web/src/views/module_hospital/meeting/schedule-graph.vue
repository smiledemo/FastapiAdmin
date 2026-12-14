<template>
  <div class="graph">
    <VueFlow
      :nodes="nodes"
      :edges="edges"
      fit-view-on-init
      :nodes-draggable="false"
      :nodes-connectable="false"
      :elements-selectable="false"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { Position, VueFlow, type Edge, type Node } from "@vue-flow/core";
import "@vue-flow/core/dist/style.css";
import "@vue-flow/core/dist/theme-default.css";
import type { Task } from "./schedule-types";

const props = defineProps<{ tasks: Task[] }>();
const nodes = computed<Node[]>(() => {
  const depths = new Map<string, number>();
  const remaining = [...props.tasks];
  for (let pass = 0; remaining.length && pass < props.tasks.length; pass++) {
    const ready = remaining.filter((row) => row.predecessors.every((key) => depths.has(key)));
    if (!ready.length) break;
    for (const row of ready) {
      depths.set(
        row.key,
        Math.max(0, ...row.predecessors.map((key) => (depths.get(key) ?? 0) + 1))
      );
      remaining.splice(remaining.indexOf(row), 1);
    }
  }
  const levels = new Map<number, number>();
  return props.tasks.map((row) => {
    const level = depths.get(row.key) ?? 0;
    const line = levels.get(level) ?? 0;
    levels.set(level, line + 1);
    return {
      id: row.key,
      label: row.title || "未命名任务",
      position: { x: level * 220, y: line * 95 },
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
    };
  });
});
const edges = computed<Edge[]>(() => {
  const keys = new Set(props.tasks.map((row) => row.key));
  return props.tasks.flatMap((row) =>
    row.predecessors
      .filter((key) => keys.has(key))
      .map((key) => ({ id: key + "-" + row.key, source: key, target: row.key }))
  );
});
</script>
<style scoped>
.graph {
  height: 20rem;
  margin-top: 0.45rem;
  border: 1px solid var(--el-border-color);
  border-radius: 0.4rem;
}
</style>
