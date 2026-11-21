<script setup>
import { computed } from "vue";
import { useAuth } from "@/hooks/core/useAuth";
import AgentManagePanel from "./AgentManagePanel.vue";
import "./manage.scss";

const { hasAuth } = useAuth({ menuOnly: true });
const canManageAgents = computed(() => hasAuth("module_ai:agents:query"));
</script>
<template>
  <div v-if="canManageAgents" class="fa-full-height agent-manage-page">
    <h2>智能体管理</h2>
    <div class="manage-content">
      <AgentManagePanel />
    </div>
  </div>
</template>
