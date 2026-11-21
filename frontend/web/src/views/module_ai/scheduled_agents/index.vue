<script setup>
import { computed } from "vue";
import { useAuth } from "@/hooks/core/useAuth";
import ScheduledAgentsView from "../agent_manage/ScheduledAgentsView.vue";
import "../agent_manage/manage.scss";

const { hasAuth } = useAuth({ menuOnly: true });
const canManageSchedules = computed(() => hasAuth("module_ai:scheduled_agents:query"));
</script>
<template>
  <div v-if="canManageSchedules" class="fa-full-height agent-manage-page">
    <h2>定时任务</h2>
    <div class="manage-content">
      <ScheduledAgentsView />
    </div>
  </div>
</template>
