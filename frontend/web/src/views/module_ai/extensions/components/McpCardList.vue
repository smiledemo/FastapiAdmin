<template>
  <div v-loading="loading">
    <div class="extension-toolbar">
      <ElInput v-model="searchQuery" placeholder="搜索 MCP" clearable /><ElButton
        @click="fetchServers"
        >刷新</ElButton
      ><ElButton type="primary" @click="handleMcpAdd">新增 MCP</ElButton>
    </div>
    <ElEmpty v-if="!loading && !filteredServers.length" description="暂无匹配 MCP" />
    <section
      v-for="group in [
        { title: '已添加', items: filteredEnabledServers },
        { title: '可添加', items: filteredDisabledServers },
      ]"
      :key="group.title"
    >
      <h3 v-if="group.items.length">{{ group.title }}</h3>
      <div class="extension-grid">
        <ElCard
          v-for="srv in group.items"
          :key="srv.slug"
          shadow="hover"
          class="extension-card"
          @click="handleCardClick(srv)"
          ><h3>{{ srv.icon }} {{ formatExtensionCardTitle(srv.name) }}</h3>
          <small>{{ srv.slug }}</small>
          <p>{{ srv.description || "无描述" }}</p>
          <ElTag v-if="srv.is_builtin">内置</ElTag
          ><ElTag v-if="srv.requires_migration" type="warning">需要迁移</ElTag
          ><ElTag v-for="tag in srv.tags || []" :key="tag" type="info">{{ tag }}</ElTag>
          <div class="extension-actions" @click.stop>
            <ElButton
              v-if="!srv.enabled && !srv.requires_migration"
              type="primary"
              :loading="isActionLoading(srv)"
              @click="handleSetServerEnabled(srv, true)"
              >添加</ElButton
            ><ElButton
              v-if="srv.enabled"
              :loading="isActionLoading(srv)"
              @click="handleRemoveServer(srv)"
              >{{ srv.is_builtin ? "移除" : "删除" }}</ElButton
            >
          </div></ElCard
        >
      </div>
    </section>
    <McpFormModal v-model:open="formModalVisible" @submitted="handleFormSubmitted" />
    <ElDialog v-model="basicInfoVisible" :title="previewServer?.name" width="min(600px,94vw)"
      ><template v-if="previewServer"
        ><p>{{ previewServer.description }}</p>
        <p>传输类型：{{ previewServer.transport }}</p>
        <p>创建人：{{ previewServer.created_by || "-" }}</p>
        <ElTag v-for="tag in previewServer.tags || []" :key="tag">{{ tag }}</ElTag></template
      ><template #footer
        ><ElButton @click="closeBasicInfo">取消</ElButton
        ><ElButton
          type="primary"
          :loading="previewServer && isActionLoading(previewServer)"
          @click="handleSetServerEnabled(previewServer, true)"
          >添加</ElButton
        ></template
      ></ElDialog
    >
  </div>
</template>
<script setup>
import { ref, computed, onMounted } from "vue";
import { useRouter } from "vue-router";
import { message, Modal } from "./support";

import { mcpApi } from "@/api/module_ai/extensions/mcp_api";
import McpFormModal from "./McpFormModal.vue";
import { formatExtensionCardTitle } from "./support";

const router = useRouter();

const loading = ref(false);
const servers = ref([]);
const searchQuery = ref("");
const formModalVisible = ref(false);
const basicInfoVisible = ref(false);
const previewServer = ref(null);
const actionLoadingSlug = ref("");

const filteredServers = computed(() => {
  const sorted = [...servers.value].sort((a, b) =>
    String(a.name || "").localeCompare(String(b.name || ""), "zh-Hans-CN", {
      sensitivity: "base",
      numeric: true,
    })
  );
  if (!searchQuery.value) return sorted;
  const q = searchQuery.value.toLowerCase();
  return sorted.filter(
    (s) => s.name.toLowerCase().includes(q) || (s.description || "").toLowerCase().includes(q)
  );
});

const filteredEnabledServers = computed(() =>
  filteredServers.value.filter((item) => !!item.enabled)
);
const filteredDisabledServers = computed(() =>
  filteredServers.value.filter((item) => !item.enabled)
);

const navigateToDetail = (server) => {
  router.push({ path: `/ai/extensions/mcp/${encodeURIComponent(server.slug)}` });
};

const handleCardClick = (server) => {
  if (server.enabled || server.requires_migration) {
    navigateToDetail(server);
    return;
  }
  openBasicInfo(server);
};

const openBasicInfo = (server) => {
  previewServer.value = server;
  basicInfoVisible.value = true;
};

const closeBasicInfo = () => {
  basicInfoVisible.value = false;
  previewServer.value = null;
};

const isActionLoading = (server) => actionLoadingSlug.value === server?.slug;

const handleMcpAdd = () => {
  formModalVisible.value = true;
};

const handleFormSubmitted = async () => {
  formModalVisible.value = false;
  await fetchServers();
};

const handleSetServerEnabled = async (server, enabled) => {
  try {
    actionLoadingSlug.value = server.slug;
    const result = await mcpApi.updateMcpServerStatus(server.slug, enabled);
    if (result.success) {
      message.success(result.message || `MCP 已${enabled ? "添加" : "移除"}`);
      if (enabled) closeBasicInfo();
      await fetchServers();
    } else {
      message.error(result.message || "操作失败");
    }
  } catch (err) {
    message.error(err.message || "操作失败");
  } finally {
    actionLoadingSlug.value = "";
  }
};

const handleRemoveServer = (server) => {
  if (server.is_builtin) {
    handleSetServerEnabled(server, false);
    return;
  }
  confirmDeleteServer(server);
};

const confirmDeleteServer = (server) => {
  Modal.confirm({
    title: "确认删除 MCP",
    content: `确定要删除 MCP "${server.name}" 吗？此操作不可撤销。`,
    okText: "删除",
    okType: "danger",
    cancelText: "取消",
    async onOk() {
      try {
        actionLoadingSlug.value = server.slug;
        const result = await mcpApi.deleteMcpServer(server.slug);
        if (result.success) {
          message.success("MCP 删除成功");
          await fetchServers();
        } else {
          message.error(result.message || "删除失败");
        }
      } catch (err) {
        message.error(err.message || "删除失败");
      } finally {
        actionLoadingSlug.value = "";
      }
    },
  });
};

const fetchServers = async () => {
  try {
    loading.value = true;
    const result = await mcpApi.getMcpServers();
    if (result.success) {
      servers.value = result.data || [];
    }
  } catch (err) {
    message.error(err.message || "获取 MCP 列表失败");
  } finally {
    loading.value = false;
  }
};

onMounted(() => {
  fetchServers();
});

defineExpose({ fetchServers, loading });
</script>
