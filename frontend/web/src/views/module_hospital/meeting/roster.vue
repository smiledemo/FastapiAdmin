<template>
  <ElForm :disabled="saving" label-position="top" @submit.prevent="save">
    <ElFormItem label="添加参会人">
      <AssessmentPeople
        v-model="selectedId"
        :path="'/meetings/' + detail.id + '/people'"
        @person="select"
      />
    </ElFormItem>
    <ElButton :disabled="!selected || members.length >= 150" @click="add">添加到名单</ElButton>
    <p v-if="!members.length">参会名单为空。</p>
    <ul v-else class="roster">
      <li v-for="(person, index) in members" :key="person.user_id">
        <strong>{{ person.name }}</strong>
        <ElSelect v-model="person.role" :aria-label="person.name + '的参会角色'">
          <ElOption v-for="(label, value) in roles" :key="value" :value="value" :label="label" />
        </ElSelect>
        <ElCheckbox v-model="person.required" :aria-label="person.name + '须参加'"
          >须参加</ElCheckbox
        >
        <ElButton link type="danger" @click="members.splice(index, 1)">移除</ElButton>
      </li>
    </ul>
    <ElButton type="primary" native-type="submit" :loading="saving">保存参会名单</ElButton>
  </ElForm>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { api } from "../archive/intake";
import AssessmentPeople from "../assessment/assessment-people.vue";
import type { Person } from "../assessment/types";
import { roles, type Detail } from "./types";

const props = defineProps<{ detail: Detail }>();
const emit = defineEmits<{ saved: [] }>();
const members = ref(props.detail.participants.map((row) => ({ ...row })));
const selectedId = ref<number>();
const selected = ref<Person>();
const saving = ref(false);
function select(person?: Person) {
  selected.value = person;
}
function add() {
  const person = selected.value;
  if (!person || members.value.some((row) => row.user_id === person.id)) return;
  members.value.push({ user_id: person.id, name: person.name, role: "attendee", required: true });
  selectedId.value = undefined;
  selected.value = undefined;
}
async function save() {
  if (saving.value) return;
  saving.value = true;
  try {
    await api(`/meetings/${props.detail.id}/roster`, {
      method: "put",
      data: {
        revision: props.detail.revision,
        participants: members.value.map(({ user_id, role, required }) => ({
          user_id,
          role,
          required,
        })),
      },
    });
    emit("saved");
  } catch {
    // Preserve pending roster edits.
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.roster {
  padding: 0;
  list-style: none;
  display: grid;
  gap: 0.5rem;
}
.roster li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}
.roster li strong {
  min-width: 6rem;
}
.roster li :deep(.el-select) {
  width: 8rem;
}
</style>
