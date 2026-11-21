<template>
  <ElDialog
    :model-value="open"
    :title="modalTitle"
    width="min(840px,94vw)"
    :show-close="canClose"
    :close-on-click-modal="canClose"
    :close-on-press-escape="canClose"
    :before-close="() => handleClose()"
    ><p>{{ modalDescription }}</p>
    <ElSteps :active="currentStep" simple
      ><ElStep v-for="label in stepLabels" :key="label" :title="label"
    /></ElSteps>
    <div class="extension-dialog-body">
      <template v-if="phase === 'selecting'"
        ><slot v-if="flow?.kind === 'remote'" name="selection" /><template v-else
          ><div class="extension-actions">
            <ElButton @click="selectAllAvailable">全选</ElButton
            ><ElButton @click="selectedSlugs = []">清空</ElButton>
          </div>
          <div v-for="skill in suiteSkills" :key="skill.slug" class="extension-selection-row">
            <ElCheckbox
              :model-value="selectedSlugs.includes(skill.slug)"
              :disabled="isInstalled(skill.slug)"
              @change="(checked) => toggleSelection(skill.slug, checked)"
            />
            <div>
              <strong>{{ skill.name }}</strong>
              <p>{{ skill.description || skill.slug }}</p>
            </div>
            <ElTag v-if="isInstalled(skill.slug)">已安装</ElTag>
          </div></template
        ></template
      >
      <template v-else-if="phase === 'preparing'"
        ><ElAlert v-if="flowError" :title="flowError" type="error" :closable="false" />
        <div v-else v-loading="true" class="extension-loading">
          正在从 {{ loadingSourceCount }} 个来源加载 {{ progressItems.length }} 个 Skill
        </div></template
      >
      <template v-else-if="phase === 'reviewing'"
        ><h4>确认安装内容（{{ readyItems.length }} 个可安装）</h4>
        <div
          v-for="item in reviewItems"
          :key="`${item.draft_id}:${item.slug}`"
          class="extension-review-row"
        >
          <div>
            <strong>{{ item.name || item.slug }}</strong>
            <p>{{ item.description || item.error || "暂无描述" }}</p>
            <ElAlert
              v-if="installTarget === 'shared' && item.warnings?.length"
              :title="item.warnings.join('；')"
              type="warning"
              :closable="false"
            /><ElTag v-if="item.success === false" type="danger">解析失败</ElTag>
          </div>
          <ElButton text type="danger" @click="removeReviewItem(item)">移除</ElButton>
        </div>
        <h4>安装位置</h4>
        <ElRadioGroup v-model="installTarget"
          ><ElRadioButton value="personal">个人 Skill</ElRadioButton
          ><ElRadioButton v-if="userStore.isAdmin" value="shared"
            >共享 Skill</ElRadioButton
          ></ElRadioGroup
        ><ElAlert
          v-if="installTarget === 'personal'"
          title="个人 Skill 仅自己可用，不加载工具、MCP 或其他 Skill 依赖；同名时完整覆盖共享版本。"
          type="info"
          :closable="false" /><ShareConfigForm
          v-else
          ref="shareConfigFormRef"
          v-model="shareConfig"
          :allowed-access-levels="allowedAccessLevels"
          :auto-select-user-dept="true" /><ElAlert
          v-if="flowError"
          :title="flowError"
          type="error"
          :closable="false"
      /></template>
      <template v-else
        ><h4>{{ phase === "installing" ? "正在安装" : resultTitle }}</h4>
        <div
          v-for="item in installItems"
          :key="`${item.source}:${item.slug}`"
          class="extension-review-row"
        >
          <div>
            <strong>{{ item.name || item.slug }}</strong>
            <p>{{ item.error || item.description }}</p>
          </div>
          <ElTag
            :type="
              item.status === 'success' ? 'success' : item.status === 'failed' ? 'danger' : 'info'
            "
            >{{
              { waiting: "等待", success: "完成", failed: "失败" }[item.status] || item.status
            }}</ElTag
          >
        </div>
        <ElAlert v-if="flowError" :title="flowError" type="error" :closable="false"
      /></template>
    </div>
    <template #footer
      ><div class="extension-toolbar">
        <slot
          v-if="phase === 'selecting' && flow?.kind === 'remote'"
          name="selection-footer"
        /><template v-else
          ><span>{{ footerSummary }}</span
          ><template v-if="phase === 'selecting'"
            ><ElButton @click="handleClose">取消</ElButton
            ><ElButton type="primary" :disabled="!selectedSlugs.length" @click="prepareSuite"
              >加载所选 Skill</ElButton
            ></template
          ><ElButton v-else-if="phase === 'preparing' && flowError" @click="handleClose"
            >关闭</ElButton
          ><template v-else-if="phase === 'reviewing'"
            ><ElButton @click="handleClose">取消</ElButton
            ><ElButton type="primary" :disabled="!readyItems.length" @click="installDrafts"
              >确认安装 {{ readyItems.length }} 个 Skill · {{ installTargetLabel }}</ElButton
            ></template
          ><ElButton v-else-if="phase === 'installing'" loading disabled>正在安装</ElButton
          ><template v-else-if="phase === 'result'"
            ><ElButton v-if="failedInstallItems.length" @click="retryFailedItems"
              >重新加载失败项</ElButton
            ><ElButton type="primary" @click="finishFlow">完成</ElButton></template
          ></template
        >
      </div></template
    ></ElDialog
  >
</template>
<script setup>
import { computed, nextTick, ref, watch } from "vue";

import ShareConfigForm from "./ShareConfigForm.vue";
import { skillApi } from "@/api/module_ai/extensions/skill_api";
import { useUserStore } from "./support";

const props = defineProps({
  open: { type: Boolean, default: false },
  flow: { type: Object, default: null },
});

const emit = defineEmits(["close", "completed"]);
const userStore = useUserStore();

const stepLabels = ["选择", "加载", "位置", "完成"];
const phase = ref("selecting");
const selectedSlugs = ref([]);
const progressItems = ref([]);
const drafts = ref([]);
const reviewItems = ref([]);
const installItems = ref([]);
const shareConfig = ref({
  version: 2,
  read_scope: { access_level: "user", department_ids: [], user_uids: [] },
  manage_scope: null,
});
const installTarget = ref("personal");
const allowedAccessLevels = ref(["user"]);
const flowError = ref("");
const shareConfigFormRef = ref(null);

const suiteSkills = computed(() => props.flow?.suite?.skills || []);
const installedSet = computed(
  () => new Set((props.flow?.installedSlugs || []).map((slug) => String(slug).toLowerCase()))
);
const currentStep = computed(
  () => ({ selecting: 0, preparing: 1, reviewing: 2, installing: 3, result: 3 })[phase.value]
);
const canClose = computed(
  () => phase.value !== "installing" && (phase.value !== "preparing" || Boolean(flowError.value))
);
const readyItems = computed(() => reviewItems.value.filter((item) => item.success !== false));
const loadingSourceCount = computed(
  () => new Set(progressItems.value.map((item) => item.source).filter(Boolean)).size
);
const shareScopeLabel = computed(() => {
  const scope = shareConfig.value.read_scope || shareConfig.value.manage_scope || shareConfig.value;
  return (
    { global: "全局共享", department: "部门共享", user: "指定人" }[scope.access_level] || "指定人"
  );
});
const installTargetLabel = computed(() =>
  installTarget.value === "personal" ? "个人 Skill" : shareScopeLabel.value
);
const failedInstallItems = computed(() =>
  installItems.value.filter((item) => item.status === "failed")
);
const successfulInstallCount = computed(
  () => installItems.value.filter((item) => item.status === "success").length
);
const resultTitle = computed(() => {
  if (!failedInstallItems.value.length) return "全部 Skill 安装完成";
  if (successfulInstallCount.value) return "部分 Skill 安装完成";
  return "Skill 安装失败";
});
const modalTitle = computed(() =>
  props.flow?.kind === "suite" ? `安装 ${props.flow.suite.name}` : props.flow?.title || "安装 Skill"
);
const modalDescription = computed(() => {
  if (props.flow?.kind === "suite")
    return `${props.flow.suite.provider} · ${props.flow.suite.description}`;
  return props.flow?.description || "加载 Skill，确认安装内容与生效范围。";
});
const footerSummary = computed(() => {
  if (phase.value === "selecting") return `将加载 ${selectedSlugs.value.length} 个 Skill`;
  if (phase.value === "preparing")
    return flowError.value ? "已清理本次生成的临时草稿" : "正在完成短时加载请求";
  if (phase.value === "reviewing")
    return `${readyItems.value.length} 个可安装 · ${installTargetLabel.value}`;
  if (phase.value === "installing") return "已成功的 Skill 不会因其他项失败而回滚";
  return `成功 ${successfulInstallCount.value} 个，失败 ${failedInstallItems.value.length} 个`;
});

const cloneShareConfig = (config) => ({
  version: 2,
  read_scope:
    config?.version === 2
      ? config.read_scope
        ? {
            access_level: config.read_scope.access_level || "user",
            department_ids: [...(config.read_scope.department_ids || [])],
            user_uids: [...(config.read_scope.user_uids || [])],
          }
        : null
      : {
          access_level: config?.access_level || "user",
          department_ids: [...(config?.department_ids || [])],
          user_uids: [...(config?.user_uids || [])],
        },
  manage_scope:
    config?.version === 2 && config.manage_scope
      ? {
          access_level: config.manage_scope.access_level || "global",
          department_ids: [...(config.manage_scope.department_ids || [])],
          user_uids: [...(config.manage_scope.user_uids || [])],
        }
      : null,
});

const isInstalled = (slug) => installedSet.value.has(String(slug).toLowerCase());
const selectAllAvailable = () => {
  selectedSlugs.value = suiteSkills.value
    .filter((skill) => !isInstalled(skill.slug))
    .map((skill) => skill.slug);
};
const toggleSelection = (slug, checked) => {
  selectedSlugs.value = checked
    ? [...new Set([...selectedSlugs.value, slug])]
    : selectedSlugs.value.filter((item) => item !== slug);
};

const removeReviewItem = (item) => {
  reviewItems.value = reviewItems.value.filter(
    (candidate) => candidate.draft_id !== item.draft_id || candidate.slug !== item.slug
  );
};

const initializeProgressItems = (requests) => {
  progressItems.value = requests.flatMap((request) =>
    request.skills.map((slug) => ({
      slug,
      name: request.skillDetails?.find((item) => item.slug === slug)?.name || slug,
      description: request.skillDetails?.find((item) => item.slug === slug)?.description || "",
      source: request.source,
      status: "waiting",
    }))
  );
};

const prepareRequests = async (requests) => {
  phase.value = "preparing";
  flowError.value = "";
  drafts.value = [];
  initializeProgressItems(requests);

  try {
    for (const request of requests) {
      const result = await skillApi.prepareRemoteSkills({
        source: request.source,
        skills: request.skills,
      });
      if (result?.data?.draft_id) drafts.value.push(result.data);
    }
    if (!drafts.value.length) throw new Error("没有可安装的 Skill");

    openReview(drafts.value);
  } catch (error) {
    const message = error?.response?.data?.detail || error.message || "加载 Skill 失败";
    await discardDrafts();
    flowError.value = message;
  }
};

const openReview = (draftPayloads) => {
  drafts.value = draftPayloads.filter((draft) => draft?.draft_id);
  reviewItems.value = drafts.value.flatMap((draft) =>
    (draft.items || []).map((item) => ({
      ...item,
      source: draft.source,
      source_type: draft.source_type,
      draft_id: draft.draft_id,
    }))
  );
  const first = drafts.value[0] || {};
  shareConfig.value = cloneShareConfig(first.default_share_config);
  allowedAccessLevels.value = first.allowed_access_levels || ["user"];
  phase.value = "reviewing";
};

const prepareSuite = () => {
  const details = suiteSkills.value.filter((skill) => selectedSlugs.value.includes(skill.slug));
  const requestsBySource = new Map();
  for (const skill of details) {
    const source = skill.source || props.flow.suite?.source;
    if (!source) continue;
    if (!requestsBySource.has(source)) {
      requestsBySource.set(source, { source, skills: [], skillDetails: [] });
    }
    const req = requestsBySource.get(source);
    req.skills.push(skill.slug);
    req.skillDetails.push(skill);
  }
  prepareRequests(Array.from(requestsBySource.values()));
};

const installDrafts = async () => {
  if (installTarget.value === "shared") {
    const validation = shareConfigFormRef.value?.validate?.();
    if (validation && !validation.valid) {
      flowError.value = validation.message || "请完善 Skill 生效范围";
      return;
    }
  }

  phase.value = "installing";
  flowError.value = "";
  installItems.value = readyItems.value.map((item) => ({ ...item, status: "waiting" }));
  try {
    for (const draft of drafts.value) {
      const slugs = readyItems.value
        .filter((item) => item.draft_id === draft.draft_id)
        .map((item) => item.slug);
      if (!slugs.length) {
        await skillApi.discardSkillInstallDraft(draft.draft_id);
        forgetDraft(draft.draft_id);
        continue;
      }

      const result =
        installTarget.value === "personal"
          ? await skillApi.confirmPersonalSkillInstallDraft(draft.draft_id, slugs)
          : await skillApi.confirmSkillInstallDraft(draft.draft_id, shareConfig.value, slugs);
      const results = result?.data || [];
      applyInstallResults(results, draft.source);
      if (!results.some((item) => item.success)) {
        await skillApi.discardSkillInstallDraft(draft.draft_id);
      }
      forgetDraft(draft.draft_id);
    }
  } catch (error) {
    await discardDrafts();
    flowError.value = error?.response?.data?.detail || error.message || "安装 Skill 失败";
    installItems.value
      .filter((item) => item.status === "waiting")
      .forEach((item) => Object.assign(item, { status: "failed", error: flowError.value }));
  } finally {
    phase.value = "result";
  }
};

const applyInstallResults = (results, source) => {
  results.forEach((result) => {
    const item = installItems.value.find(
      (candidate) =>
        candidate.slug === (result.requested_slug || result.slug) && candidate.source === source
    );
    if (!item) return;
    Object.assign(item, {
      status: result.success ? "success" : "failed",
      error: result.error || "",
    });
  });
};

const forgetDraft = (draftId) => {
  drafts.value = drafts.value.filter((draft) => draft.draft_id !== draftId);
};

const discardDrafts = async () => {
  const draftIds = drafts.value.map((draft) => draft.draft_id);
  drafts.value = [];
  await Promise.allSettled(draftIds.map((draftId) => skillApi.discardSkillInstallDraft(draftId)));
};

const handleClose = async () => {
  if (!canClose.value) return;
  if (phase.value === "result") {
    finishFlow();
    return;
  }
  if (phase.value === "reviewing") await discardDrafts();
  emit("close");
};

const retryFailedItems = () => {
  const requestsBySource = new Map();
  failedInstallItems.value.forEach((item) => {
    if (item.source_type !== "remote" || !item.source) return;
    if (!requestsBySource.has(item.source)) requestsBySource.set(item.source, []);
    requestsBySource.get(item.source).push(item.slug);
  });
  const requests = [...requestsBySource].map(([source, skills]) => ({ source, skills }));
  if (!requests.length) {
    flowError.value = "该失败项需要从原入口重新上传";
    return;
  }
  prepareRequests(requests);
};

const finishFlow = () => {
  emit("completed", {
    success: successfulInstallCount.value,
    failed: failedInstallItems.value.length,
  });
  emit("close");
};

watch(
  () => [props.open, props.flow],
  async ([open]) => {
    if (!open || !props.flow) return;
    flowError.value = "";
    drafts.value = [];
    reviewItems.value = [];
    installItems.value = [];
    installTarget.value = "personal";

    if (props.flow.kind === "suite") {
      phase.value = "selecting";
      selectAllAvailable();
      return;
    }
    if (props.flow.kind === "remote" && !props.flow.requests?.length) {
      phase.value = "selecting";
      return;
    }
    if (props.flow.kind === "draft") {
      openReview(props.flow.drafts || []);
      return;
    }
    await nextTick();
    prepareRequests(props.flow.requests || []);
  },
  { immediate: true }
);
</script>
