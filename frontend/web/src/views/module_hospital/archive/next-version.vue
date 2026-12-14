<template>
  <ElForm label-position="top" :disabled="working || attempted" @submit.prevent>
    <ElFormItem label="档案名称"><ElInput v-model="title" maxlength="150" /></ElFormItem>
    <ElFormItem label="档号"><ElInput v-model="documentNumber" maxlength="100" /></ElFormItem>
    <div class="dates">
      <ElFormItem label="形成日期"
        ><ElDatePicker v-model="formedOn" type="date" value-format="YYYY-MM-DD"
      /></ElFormItem>
      <ElFormItem label="有效期开始"
        ><ElDatePicker v-model="validFrom" type="date" value-format="YYYY-MM-DD"
      /></ElFormItem>
      <ElFormItem label="有效期截止"
        ><ElDatePicker v-model="validUntil" type="date" value-format="YYYY-MM-DD"
      /></ElFormItem>
    </div>
    <ElFormItem label="新版本文件"
      ><input type="file" :disabled="working || attempted" @change="selectFile"
    /></ElFormItem>
    <p>新版本沿用原版本的目录、分类、责任科室、院区和密级。</p>
  </ElForm>
  <div class="actions">
    <ElButton type="primary" :loading="working" :disabled="!file || !title.trim()" @click="save">
      {{ attempted ? "重试上传新版本" : "保存并上传" }}
    </ElButton>
    <span role="status">{{ progress }}</span>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, formatMiB, importFile, newJob, type Draft, type DraftFields } from "./intake";

type Source = DraftFields & {
  id: number;
  archive_id: number;
  title: string;
  document_number?: string;
  formed_on?: string;
  valid_from?: string;
  valid_until?: string;
  responsible_user_id?: number;
  retention_years?: number;
  retention_permanent: boolean;
  paper_location?: string;
};

const props = defineProps<{ source: Source; fileLimit: number }>();
const emit = defineEmits<{ created: [versionId: number] }>();
const title = ref(props.source.title);
const documentNumber = ref(props.source.document_number || "");
const formedOn = ref(props.source.formed_on);
const validFrom = ref(props.source.valid_from);
const validUntil = ref(props.source.valid_until);
const file = ref<File>();
const working = ref(false);
const attempted = ref(false);
const progress = ref("");
const job = newJob();

function selectFile(event: Event) {
  const input = event.currentTarget as HTMLInputElement;
  file.value = input.files?.[0];
  if (file.value && (!file.value.size || file.value.size > props.fileLimit)) {
    ElMessage.warning("请选择非空文件，单个文件上限为 " + formatMiB(props.fileLimit));
    input.value = "";
    file.value = undefined;
  }
}

async function save() {
  if (working.value || !file.value || !title.value.trim()) return;
  if (validFrom.value && validUntil.value && validFrom.value > validUntil.value) {
    ElMessage.warning("有效期截止日期须不早于开始日期");
    return;
  }
  const source = props.source;
  const fields = {
    directory_id: source.directory_id,
    category_id: source.category_id,
    owner_dept_id: source.owner_dept_id,
    campus_ids: source.campus_ids,
    classification: source.classification,
  };
  working.value = true;
  attempted.value = true;
  try {
    progress.value = "正在登记新版本";
    job.draft ||= await api<Draft>(`/archives/${source.archive_id}/versions`, {
      method: "post",
      headers: { "Idempotency-Key": job.key },
      data: {
        ...fields,
        base_version_id: source.id,
        title: title.value.trim(),
        document_number: documentNumber.value.trim() || null,
        formed_on: formedOn.value || null,
        valid_from: validFrom.value || null,
        valid_until: validUntil.value || null,
        responsible_user_id: source.responsible_user_id,
        retention_years: source.retention_years,
        retention_permanent: source.retention_permanent,
        paper_location: source.paper_location,
      },
    });
    progress.value = "正在上传新版本原件";
    await importFile(job, fields, title.value.trim(), file.value);
    ElMessage.success("新版本原件已登记");
    emit("created", job.draft.id);
  } catch {
    progress.value = "提交未确认，可在当前窗口重试";
  } finally {
    working.value = false;
  }
}

async function canClose() {
  if (working.value) return false;
  if (!attempted.value || job.done) return true;
  return Boolean(
    await ElMessageBox.confirm(
      "关闭后将结束本次上传，已生成的草稿可在档案列表查看。",
      "关闭新版本上传"
    ).catch(() => false)
  );
}
defineExpose({ canClose });
</script>

<style scoped>
.dates,
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.dates :deep(.el-date-editor) {
  width: 10rem;
}
</style>
