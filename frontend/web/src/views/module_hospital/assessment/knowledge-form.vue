<template>
  <ElForm label-position="top" :disabled="saving" @submit.prevent="submit">
    <p>材料 {{ seed.sourceTitle }}</p>
    <ElFormItem label="知识标题">
      <ElInput v-model="title" maxlength="150" />
    </ElFormItem>
    <ElFormItem label="分享范围">
      <ElRadioGroup v-model="sharing">
        <ElRadioButton value="project">有权查看项目的人员</ElRadioButton>
        <ElRadioButton value="department">项目所属科室成员</ElRadioButton>
      </ElRadioGroup>
    </ElFormItem>
    <ElFormItem label="下次复核日期">
      <ElDatePicker v-model="due" type="date" value-format="YYYY-MM-DD" />
    </ElFormItem>
    <ElFormItem label="提交依据">
      <ElInput v-model="reason" type="textarea" maxlength="350" />
    </ElFormItem>
    <ElButton
      type="primary"
      native-type="submit"
      :loading="saving"
      :disabled="!title.trim() || !due || !reason.trim()"
      >提交审核</ElButton
    >
  </ElForm>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { api } from "../archive/intake";

type Seed = {
  roundId: number;
  nodeId: number;
  evidenceId: number;
  sourceTitle: string;
  revisesId?: number;
  title?: string;
  sharing?: "project" | "department";
};
const props = defineProps<{ path: string; seed: Seed }>();
const emit = defineEmits<{ done: [] }>();
const title = ref(props.seed.title || props.seed.sourceTitle);
const sharing = ref(props.seed.sharing || "project");
const due = ref("");
const reason = ref("");
const saving = ref(false);
async function submit() {
  if (saving.value || !title.value.trim() || !due.value || !reason.value.trim()) return;
  saving.value = true;
  try {
    await api(props.path, {
      method: "post",
      data: {
        round_id: props.seed.roundId,
        node_id: props.seed.nodeId,
        evidence_id: props.seed.evidenceId,
        revises_id: props.seed.revisesId,
        title: title.value.trim(),
        sharing: sharing.value,
        review_due: due.value,
        reason: reason.value.trim(),
      },
    });
    emit("done");
  } catch {
    // Keep the draft available for correction.
  } finally {
    saving.value = false;
  }
}
</script>
