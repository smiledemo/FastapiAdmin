<template>
  <ElDialog v-model="visible" :title="editMode ? '编辑 MCP' : '新增 MCP'" width="min(680px,94vw)"
    ><div class="extension-dialog-body">
      <ElForm label-position="top"
        ><ElFormItem label="标识" required
          ><ElInput v-model="form.slug" :disabled="editMode" /></ElFormItem
        ><ElFormItem label="名称" required><ElInput v-model="form.name" /></ElFormItem
        ><ElFormItem label="描述"><ElInput v-model="form.description" type="textarea" /></ElFormItem
        ><ElFormItem label="传输类型" required
          ><ElSelect v-model="form.transport"
            ><ElOption label="Streamable HTTP" value="streamable_http" /><ElOption
              label="SSE"
              value="sse" /></ElSelect></ElFormItem
        ><ElFormItem label="MCP URL" required
          ><ElInput v-model="form.url" placeholder="https://example.com/mcp" /></ElFormItem
        ><ElFormItem label="请求头（JSON）"
          ><ElInput
            v-model="form.headersText"
            type="textarea"
            :rows="4"
            placeholder='{"Authorization":"Bearer ..."}'
        /></ElFormItem>
        <div class="extension-form-grid">
          <ElFormItem label="HTTP 超时（秒）"
            ><ElInputNumber v-model="form.timeout" :min="1" /></ElFormItem
          ><ElFormItem label="SSE 读取超时（秒）"
            ><ElInputNumber v-model="form.sse_read_timeout" :min="1"
          /></ElFormItem>
        </div>
        <ElFormItem label="标签"
          ><ElSelect
            v-model="form.tags"
            multiple
            filterable
            allow-create
            default-first-option /></ElFormItem
        ><ElFormItem label="图标（emoji）"><ElInput v-model="form.icon" /></ElFormItem
      ></ElForm>
    </div>
    <template #footer
      ><ElButton @click="visible = false">取消</ElButton
      ><ElButton type="primary" :loading="formLoading" @click="handleFormSubmit"
        >保存</ElButton
      ></template
    ></ElDialog
  >
</template>
<script setup>
import { ref, reactive, computed, watch } from "vue";
import { message } from "./support";
import { mcpApi } from "@/api/module_ai/extensions/mcp_api";

const props = defineProps({
  open: { type: Boolean, default: false },
  editMode: { type: Boolean, default: false },
  editData: { type: Object, default: null },
});

const emit = defineEmits(["update:open", "submitted"]);

const visible = computed({
  get: () => props.open,
  set: (val) => emit("update:open", val),
});

const formLoading = ref(false);

const form = reactive({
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

watch(
  () => props.open,
  (val) => {
    if (val && props.editData) {
      Object.assign(form, {
        slug: props.editData.slug || "",
        name: props.editData.name || "",
        description: props.editData.description || "",
        transport: props.editData.transport || "streamable_http",
        url: props.editData.url || "",
        headersText: props.editData.headers ? JSON.stringify(props.editData.headers, null, 2) : "",
        timeout: props.editData.timeout,
        sse_read_timeout: props.editData.sse_read_timeout,
        tags: props.editData.tags || [],
        icon: props.editData.icon || "",
      });
    } else if (val && !props.editData) {
      Object.assign(form, {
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
    }
  },
  { immediate: true }
);

const handleFormSubmit = async () => {
  try {
    formLoading.value = true;
    let headers = null;
    if (form.headersText.trim()) {
      try {
        headers = JSON.parse(form.headersText);
      } catch {
        message.error("请求头 JSON 格式错误");
        return;
      }
    }
    const data = {
      slug: form.slug,
      name: form.name,
      description: form.description || null,
      transport: form.transport,
      url: form.url || null,
      headers,
      timeout: form.timeout || null,
      sse_read_timeout: form.sse_read_timeout || null,
      tags: form.tags.length > 0 ? form.tags : null,
      icon: form.icon || null,
    };
    if (!data.slug?.trim()) {
      message.error("MCP 标识不能为空");
      return;
    }
    if (!data.name?.trim()) {
      message.error("MCP 名称不能为空");
      return;
    }
    if (!data.transport) {
      message.error("请选择传输类型");
      return;
    }
    if (["sse", "streamable_http"].includes(data.transport)) {
      if (!data.url?.trim()) {
        message.error("HTTP 类型必须填写 MCP URL");
        return;
      }
    }
    if (props.editMode) {
      const { slug, ...updateData } = data;
      const result = await mcpApi.updateMcpServer(props.editData?.slug || slug, updateData);
      if (result.success) {
        message.success("MCP 更新成功");
      } else {
        message.error(result.message || "更新失败");
        return;
      }
    } else {
      const result = await mcpApi.createMcpServer(data);
      if (result.success) {
        message.success("MCP 创建成功");
      } else {
        message.error(result.message || "创建失败");
        return;
      }
    }
    visible.value = false;
    emit("submitted");
  } catch (err) {
    message.error(err.message || "操作失败");
  } finally {
    formLoading.value = false;
  }
};
</script>
