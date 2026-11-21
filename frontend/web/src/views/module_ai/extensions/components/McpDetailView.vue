<template>
  <div class="extension-detail" v-loading="loading">
    <div class="extension-toolbar">
      <ElButton @click="goBack">返回</ElButton>
      <h3>{{ server?.name || "MCP 详情" }}</h3>
      <template v-if="server"
        ><ElButton
          :disabled="server.requires_migration"
          :loading="!!testLoading"
          @click="handleTestServer"
          >测试连接</ElButton
        ><ElButton :disabled="isEditing || server.is_builtin" @click="startEdit">编辑</ElButton
        ><ElButton type="danger" plain @click="handleDangerAction">{{
          actionLabel
        }}</ElButton></template
      >
    </div>
    <ElEmpty v-if="!loading && !server" description="未找到 MCP" />
    <template v-if="server"
      ><ElAlert
        v-if="server.requires_migration"
        type="warning"
        :closable="false"
        title="历史 stdio MCP 已禁用，请编辑并迁移为远程 MCP" /><ElTabs v-model="detailTab"
        ><ElTabPane label="信息" name="general"
          ><template v-if="isEditing"
            ><ElForm label-position="top"
              ><ElFormItem label="标识" required
                ><ElInput v-model="editForm.slug" :disabled="true" /></ElFormItem
              ><ElFormItem label="名称" required><ElInput v-model="editForm.name" /></ElFormItem
              ><ElFormItem label="描述"
                ><ElInput v-model="editForm.description" type="textarea" /></ElFormItem
              ><ElFormItem label="传输类型" required
                ><ElSelect v-model="editForm.transport"
                  ><ElOption label="Streamable HTTP" value="streamable_http" /><ElOption
                    label="SSE"
                    value="sse" /></ElSelect></ElFormItem
              ><ElFormItem label="MCP URL" required
                ><ElInput
                  v-model="editForm.url"
                  placeholder="https://example.com/mcp" /></ElFormItem
              ><ElFormItem label="请求头（JSON）"
                ><ElInput
                  v-model="editForm.headersText"
                  type="textarea"
                  :rows="4"
                  placeholder='{"Authorization":"Bearer ..."}'
              /></ElFormItem>
              <div class="extension-form-grid">
                <ElFormItem label="HTTP 超时（秒）"
                  ><ElInputNumber v-model="editForm.timeout" :min="1" /></ElFormItem
                ><ElFormItem label="SSE 读取超时（秒）"
                  ><ElInputNumber v-model="editForm.sse_read_timeout" :min="1"
                /></ElFormItem>
              </div>
              <ElFormItem label="标签"
                ><ElSelect
                  v-model="editForm.tags"
                  multiple
                  filterable
                  allow-create
                  default-first-option /></ElFormItem
              ><ElFormItem label="图标（emoji）"
                ><ElInput v-model="editForm.icon" /></ElFormItem></ElForm
            ><ElButton @click="cancelEdit">取消</ElButton
            ><ElButton type="primary" :loading="editLoading" @click="handleSaveEdit"
              >保存</ElButton
            ></template
          ><ElDescriptions v-else :column="1" border
            ><ElDescriptionsItem label="标识">{{ server.slug }}</ElDescriptionsItem
            ><ElDescriptionsItem label="名称">{{ server.name }}</ElDescriptionsItem
            ><ElDescriptionsItem label="描述">{{ server.description || "-" }}</ElDescriptionsItem
            ><ElDescriptionsItem label="传输类型">{{ server.transport }}</ElDescriptionsItem
            ><ElDescriptionsItem label="URL">{{ server.url || "-" }}</ElDescriptionsItem
            ><ElDescriptionsItem v-if="server.requires_migration" label="历史命令">{{
              server.command || "-"
            }}</ElDescriptionsItem>
            <ElDescriptionsItem v-if="server.requires_migration" label="历史参数">
              <pre>{{ JSON.stringify(server.args || [], null, 2) }}</pre>
            </ElDescriptionsItem>
            <ElDescriptionsItem v-if="server.requires_migration" label="历史环境变量">
              <pre>{{ JSON.stringify(server.env || {}, null, 2) }}</pre>
            </ElDescriptionsItem>
            <ElDescriptionsItem label="请求头">
              <pre>{{ JSON.stringify(server.headers || {}, null, 2) }}</pre></ElDescriptionsItem
            ><ElDescriptionsItem label="HTTP 超时">{{ server.timeout || "-" }}</ElDescriptionsItem
            ><ElDescriptionsItem label="SSE 读取超时">{{
              server.sse_read_timeout || "-"
            }}</ElDescriptionsItem
            ><ElDescriptionsItem label="标签">{{
              (server.tags || []).join("、")
            }}</ElDescriptionsItem
            ><ElDescriptionsItem label="创建时间">{{
              formatTime(server.created_at)
            }}</ElDescriptionsItem
            ><ElDescriptionsItem label="更新时间">{{
              formatTime(server.updated_at)
            }}</ElDescriptionsItem></ElDescriptions
          ></ElTabPane
        >
        <ElTabPane v-if="!server.requires_migration" :label="`工具 (${tools.length})`" name="tools"
          ><div class="extension-toolbar">
            <ElInput v-model="toolSearchText" placeholder="搜索工具" clearable /><ElButton
              :loading="toolsLoading"
              @click="fetchTools"
              >刷新</ElButton
            >
          </div>
          <ElAlert
            v-if="toolsError"
            :title="toolsError"
            type="error"
            :closable="false" /><ElCollapse v-loading="toolsLoading"
            ><ElCollapseItem v-for="tool in filteredTools" :key="tool.name" :name="tool.name"
              ><template #title
                ><span>{{ tool.name }}</span
                ><ElTag :type="tool.enabled ? 'success' : 'info'">{{
                  tool.enabled ? "启用" : "禁用"
                }}</ElTag></template
              >
              <p class="preserve-text">{{ tool.description }}</p>
              <div class="extension-actions">
                <ElButton @click="copyToolName(tool.name)">复制名称</ElButton
                ><ElButton
                  :loading="toggleToolLoading === tool.name"
                  @click="handleToggleTool(tool)"
                  >{{ tool.enabled ? "禁用" : "启用" }}</ElButton
                >
              </div>
              <ElTable
                :data="
                  Object.entries(tool.parameters || {}).map(([name, param]) => ({
                    name,
                    ...param,
                    required: (tool.required || []).includes(name),
                  }))
                "
                ><ElTableColumn prop="name" label="参数" /><ElTableColumn
                  prop="type"
                  label="类型"
                /><ElTableColumn prop="description" label="说明" /><ElTableColumn label="必填"
                  ><template #default="{ row }">{{
                    row.required ? "是" : "否"
                  }}</template></ElTableColumn
                ></ElTable
              ></ElCollapseItem
            ></ElCollapse
          ><ElEmpty
            v-if="!toolsLoading && !toolsError && !filteredTools.length"
            description="暂无工具" /></ElTabPane></ElTabs
    ></template>
  </div>
</template>
<script setup>
import "../extensions.scss";
import { ref, reactive, computed, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { message, Modal } from "./support";

import { mcpApi } from "@/api/module_ai/extensions/mcp_api";
import { formatFullDateTime } from "./support";

const route = useRoute();
const router = useRouter();
const slug = computed(() => decodeURIComponent(route.params.slug ?? route.params.name));

const loading = ref(false);
const server = ref(null);
const detailTab = ref("general");
const testLoading = ref(null);

const tools = ref([]);
const toolsLoading = ref(false);
const toolsError = ref(null);
const toolSearchText = ref("");
const toggleToolLoading = ref(null);

const isEditing = ref(false);
const editLoading = ref(false);

const editForm = reactive({
  slug: "",
  name: "",
  description: "",
  transport: "streamable_http",
  url: "",
  headersText: "",
  timeout: null,
  sse_read_timeout: null,
  tags: [],
  icon: "",
});

const actionLabel = computed(() => {
  if (server.value?.requires_migration) return "删除";
  if (server.value?.enabled === false) return "添加";
  return server.value?.is_builtin ? "移除" : "删除";
});

const filteredTools = computed(() => {
  if (!toolSearchText.value) return tools.value;
  const search = toolSearchText.value.toLowerCase();
  return tools.value.filter(
    (t) =>
      t.name.toLowerCase().includes(search) ||
      (t.description && t.description.toLowerCase().includes(search))
  );
});

const goBack = () => {
  router.push({ path: "/ai/extensions", query: { tab: "mcp" } });
};

const formatTime = (timeStr) => formatFullDateTime(timeStr);

const resetEditForm = (data) => {
  Object.assign(editForm, {
    slug: data?.slug || "",
    name: data?.name || "",
    description: data?.description || "",
    transport: data?.requires_migration ? "streamable_http" : data?.transport || "streamable_http",
    url: data?.url || "",
    headersText: data?.headers ? JSON.stringify(data.headers, null, 2) : "",
    timeout: data?.timeout,
    sse_read_timeout: data?.sse_read_timeout,
    tags: data?.tags || [],
    icon: data?.icon || "",
  });
};

const startEdit = () => {
  if (!server.value) return;
  detailTab.value = "general";
  resetEditForm(server.value);
  isEditing.value = true;
};

const cancelEdit = () => {
  isEditing.value = false;
  resetEditForm(server.value);
};

const buildEditPayload = () => {
  let headers = null;
  if (editForm.headersText.trim()) {
    try {
      headers = JSON.parse(editForm.headersText);
    } catch {
      message.error("请求头 JSON 格式错误");
      return null;
    }
  }

  return {
    name: editForm.name,
    description: editForm.description || null,
    transport: editForm.transport,
    url: editForm.url || null,
    headers,
    timeout: editForm.timeout || null,
    sse_read_timeout: editForm.sse_read_timeout || null,
    tags: editForm.tags.length > 0 ? editForm.tags : null,
    icon: editForm.icon || null,
  };
};

const validateEditPayload = (data) => {
  if (!data.name?.trim()) {
    message.error("MCP 名称不能为空");
    return false;
  }
  if (!data.transport) {
    message.error("请选择传输类型");
    return false;
  }
  if (["sse", "streamable_http"].includes(data.transport) && !data.url?.trim()) {
    message.error("HTTP 类型必须填写 MCP URL");
    return false;
  }
  return true;
};

const handleSaveEdit = async () => {
  if (!server.value) return;
  const data = buildEditPayload();
  if (!data || !validateEditPayload(data)) return;

  try {
    editLoading.value = true;
    const result = await mcpApi.updateMcpServer(server.value.slug, data);
    if (result.success) {
      message.success("MCP 更新成功");
      isEditing.value = false;
      await fetchServer();
    } else {
      message.error(result.message || "更新失败");
    }
  } catch (err) {
    message.error(err.message || "更新失败");
  } finally {
    editLoading.value = false;
  }
};

const fetchServer = async () => {
  try {
    loading.value = true;
    const result = await mcpApi.getMcpServer(slug.value);
    if (result.success) {
      if (result.data?.enabled === false && !result.data?.requires_migration) {
        server.value = null;
        message.info("请先添加 MCP 后再查看详情");
        router.replace({ path: "/ai/extensions", query: { tab: "mcp" } });
        return;
      }
      server.value = result.data;
    } else {
      message.error(result.message || "获取 MCP 详情失败");
    }
  } catch (err) {
    message.error(err.message || "获取 MCP 详情失败");
  } finally {
    loading.value = false;
  }
};

const fetchTools = async () => {
  if (!server.value) return;
  try {
    toolsLoading.value = true;
    toolsError.value = null;
    const result = await mcpApi.getMcpServerTools(server.value.slug);
    if (result.success) {
      tools.value = result.data || [];
    } else {
      toolsError.value = result.message || "获取工具列表失败";
      tools.value = [];
    }
  } catch (err) {
    toolsError.value = err.message || "获取工具列表失败";
    tools.value = [];
  } finally {
    toolsLoading.value = false;
  }
};

const handleToggleTool = async (tool) => {
  if (!server.value) return;
  try {
    toggleToolLoading.value = tool.name;
    const result = await mcpApi.toggleMcpServerTool(server.value.slug, tool.name);
    if (result.success) {
      message.success(result.message);
      const targetTool = tools.value.find((t) => t.name === tool.name);
      if (targetTool) targetTool.enabled = result.enabled;
    } else {
      message.error(result.message || "操作失败");
    }
  } catch (err) {
    message.error(err.message || "操作失败");
  } finally {
    toggleToolLoading.value = null;
  }
};

const copyToolName = async (toolName) => {
  try {
    await navigator.clipboard.writeText(toolName);
    message.success("已复制到剪贴板");
  } catch {
    message.error("复制失败");
  }
};

const handleTestServer = async () => {
  if (!server.value) return;
  try {
    testLoading.value = server.value.name;
    const result = await mcpApi.testMcpServer(server.value.slug);
    if (result.success) {
      message.success(result.message);
    } else {
      message.warning(result.message || "连接失败");
    }
  } catch (err) {
    message.error(err.message || "测试失败");
  } finally {
    testLoading.value = null;
  }
};

const handleDangerAction = async () => {
  if (!server.value) return;
  if (server.value.requires_migration) {
    confirmDeleteServer(server.value);
    return;
  }
  if (server.value.enabled === false) {
    await handleSetServerEnabled(server.value, true);
    return;
  }
  if (server.value.is_builtin) {
    await handleSetServerEnabled(server.value, false);
    return;
  }
  confirmDeleteServer(server.value);
};

const handleSetServerEnabled = async (srv, enabled) => {
  try {
    const result = await mcpApi.updateMcpServerStatus(srv.slug, enabled);
    if (result.success) {
      message.success(result.message || `MCP 已${enabled ? "添加" : "移除"}`);
      await fetchServer();
    } else {
      message.error(result.message || "操作失败");
    }
  } catch (err) {
    message.error(err.message || "操作失败");
  }
};

const confirmDeleteServer = (srv) => {
  Modal.confirm({
    title: "确认删除 MCP",
    content: `确定要删除 MCP "${srv.name}" 吗？此操作不可撤销。`,
    okText: "删除",
    okType: "danger",
    cancelText: "取消",
    async onOk() {
      try {
        const result = await mcpApi.deleteMcpServer(srv.slug);
        if (result.success) {
          message.success("MCP 删除成功");
          router.push({ path: "/ai/extensions", query: { tab: "mcp" } });
        } else {
          message.error(result.message || "删除失败");
        }
      } catch (err) {
        message.error(err.message || "删除失败");
      }
    },
  });
};

watch(detailTab, (tab) => {
  if (tab === "tools" && server.value) {
    fetchTools();
  }
});

onMounted(() => {
  fetchServer();
});
</script>
