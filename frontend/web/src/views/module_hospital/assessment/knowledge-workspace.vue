<template>
  <section class="knowledge-workspace" v-loading="loading">
    <ElRadioGroup v-model="surface" aria-label="知识工作台入口">
      <ElRadioButton value="project">项目知识库</ElRadioButton>
      <ElRadioButton value="personal">个人知识</ElRadioButton>
    </ElRadioGroup>
    <PersonalKnowledge
      v-if="personalOpened"
      v-show="surface === 'personal'"
      :project="personalProject"
      :active="personalActive"
    />
    <template v-if="surface === 'project'">
      <div class="selectors">
        <ElSelect v-model="businessType" aria-label="知识项目类型" @change="changeType">
          <ElOption label="大型医院巡查" value="LARGE_HOSPITAL_INSPECTION" />
          <ElOption label="三级医院等级评审" value="TERTIARY_HOSPITAL_ACCREDITATION" />
        </ElSelect>
        <ElSelect
          v-model="projectId"
          aria-label="知识项目"
          placeholder="选择知识所属项目"
          filterable
        >
          <ElOption v-for="item in projects" :key="item.id" :value="item.id" :label="item.title" />
        </ElSelect>
        <ElButton v-if="more" :disabled="loading" @click="load(projects.length)">更多项目</ElButton>
      </div>
      <p v-if="failed" role="alert">
        知识项目加载失败。<ElButton link @click="load(0)">重试</ElButton>
      </p>
      <p v-else-if="!loading && !projects.length">此类型暂无可查看的项目。</p>
      <AssessmentKnowledge
        v-if="projectId && !failed"
        :key="projectPath"
        :path="projectPath + '/knowledge'"
        :project-target="{ businessType, projectId }"
      />
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref, watch } from "vue";
import { api } from "../archive/intake";
import { portalLinks } from "../portal-links";
import AssessmentKnowledge from "./knowledge.vue";
import PersonalKnowledge from "./personal-knowledge.vue";
import type { BusinessType, Page, Project } from "./types";

const props = defineProps<{ preferAccreditation?: boolean }>();
const links = inject(portalLinks);
const surface = ref<"project" | "personal">("project");
const personalOpened = ref(false);
const personalActive = computed(
  () => surface.value === "personal" && (!links || links.active.value === "knowledge")
);
const businessType = ref<BusinessType>(
  props.preferAccreditation ? "TERTIARY_HOSPITAL_ACCREDITATION" : "LARGE_HOSPITAL_INSPECTION"
);
const projectId = ref<number>();
const projects = ref<Project[]>([]);
const personalProject = computed(() => {
  const project = projects.value.find((item) => item.id === projectId.value);
  return project && { id: project.id, title: project.title, business_type: businessType.value };
});
const more = ref(false);
const failed = ref(false);
const loading = ref(false);
const projectPath = computed(
  () => `/assessments/${businessType.value}/projects/${projectId.value}`
);
let request = 0;

async function load(offset: number) {
  const current = ++request;
  loading.value = true;
  failed.value = false;
  try {
    const result = await api<Page<Project>>(`/assessments/${businessType.value}/projects`, {
      params: { offset },
    });
    if (current !== request) return;
    projects.value = offset ? [...projects.value, ...result.items] : result.items;
    if (!projects.value.some((row) => row.id === projectId.value))
      projectId.value = projects.value[0]?.id;
    more.value = result.has_more;
  } catch {
    if (current === request) failed.value = true;
  } finally {
    if (current === request) loading.value = false;
  }
}
function changeType() {
  projectId.value = undefined;
  projects.value = [];
  more.value = false;
  void load(0);
}
onMounted(() => void load(0));
watch(surface, (value) => {
  if (value === "personal") personalOpened.value = true;
});
</script>

<style scoped>
.knowledge-workspace {
  display: grid;
  gap: 0.8rem;
}
.selectors {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.selectors :deep(.el-select) {
  width: min(100%, 16rem);
}
</style>
