<template>
  <div v-loading="loading">
    <div class="extension-toolbar">
      <ElInput v-model="searchQuery" placeholder="搜索技能" clearable /><ElButton
        @click="fetchSkills({ refreshPersonal: true })"
        >刷新</ElButton
      ><ElUpload
        :show-file-list="false"
        accept=".zip,.md"
        :before-upload="beforeSkillUpload"
        :http-request="handleImportUpload"
        ><ElButton :loading="importing">上传 Skill</ElButton></ElUpload
      ><ElButton type="primary" @click="handleOpenRemoteInstall">远程安装</ElButton
      ><ElButton v-if="!isBatchDeleteMode" @click="isBatchDeleteMode = true">批量删除</ElButton
      ><ElButton v-else @click="exitBatchDeleteMode">退出批量选择</ElButton>
    </div>
    <div v-if="isBatchDeleteMode" class="extension-toolbar">
      <span>已选 {{ selectedCardSlugs.length }} 个</span
      ><ElButton @click="handleBatchSelectAll">全选</ElButton
      ><ElButton @click="handleBatchSelectNone">清空</ElButton
      ><ElButton @click="handleBatchSelectInvert">反选</ElButton
      ><ElButton type="danger" :disabled="!selectedCardSlugs.length" @click="handleBatchDelete"
        >删除所选</ElButton
      >
    </div>
    <ElEmpty v-if="!loading && !visibleSkillGroups.length" description="暂无匹配技能" />
    <section v-for="group in visibleSkillGroups" :key="group.key">
      <h3>{{ group.title }}</h3>
      <div class="extension-grid">
        <ElCard
          v-for="skill in group.skills"
          :key="`${group.key}:${skill.slug || skill.id}`"
          class="extension-card"
          :class="{ selected: !skill.isSuite && selectedCardSlugs.includes(skill.slug) }"
          shadow="hover"
          @click="skill.isSuite ? openRecommendedSuite(skill) : handleCardClick(skill)"
          ><h3>{{ formatExtensionCardTitle(skill.name) }}</h3>
          <small>{{ skill.slug || skill.provider }}</small>
          <p>{{ skill.description || "暂无描述" }}</p>
          <template v-if="skill.isSuite"
            ><ElTag>{{ skill.skills.length }} 个 Skill</ElTag
            ><ElTag type="info"
              >已安装
              {{
                skill.skills.filter((item) =>
                  installedPersonalSkillKeys.has(String(item.slug).toLowerCase())
                ).length
              }}</ElTag
            ></template
          ><template v-else
            ><ElTag v-for="(tag, idx) in skillCardTags(skill)" :key="idx" type="info">{{
              typeof tag === "string" ? tag : tag.name
            }}</ElTag>
            <div class="extension-actions" @click.stop>
              <ElCheckbox
                v-if="
                  isBatchDeleteMode &&
                  canManageSkill(skill) &&
                  skill.sourceType !== 'builtin' &&
                  skill.sourceScope !== 'personal'
                "
                :model-value="selectedCardSlugs.includes(skill.slug)"
                @change="handleToggleCardSelect(skill.slug)"
                >选择</ElCheckbox
              ><ElButton
                v-if="skill.sourceScope !== 'personal'"
                :disabled="!canManageSkill(skill)"
                :loading="isSkillToggling(skill.slug)"
                @click="handleToggleSkillEnabled(skill)"
                >{{ skill.enabled === false ? "启用" : "禁用" }}</ElButton
              >
            </div></template
          ></ElCard
        >
      </div>
    </section>
    <ElDialog
      v-model="skillPreviewVisible"
      :title="previewSkill?.name || '技能预览'"
      width="min(900px,94vw)"
      ><div v-loading="skillPreviewLoading" class="extension-dialog-body">
        <ElAlert
          v-if="skillPreviewError"
          :title="skillPreviewError"
          type="error"
          :closable="false"
        /><MarkdownPreview v-else :content="skillPreviewMarkdown" />
      </div>
      <template #footer
        ><template v-if="previewSkill"
          ><ElButton
            v-if="canDeletePreviewSkill"
            type="danger"
            :loading="deletingPreviewSkill"
            @click="confirmDeletePreviewSkill"
            >删除</ElButton
          ><ElButton
            v-if="previewSkill.sourceScope !== 'personal'"
            :disabled="!canManageSkill(previewSkill)"
            :loading="isSkillToggling(previewSkill.slug)"
            @click="handlePreviewToggle"
            >{{ previewSkill.enabled === false ? "启用" : "禁用" }}</ElButton
          ><ElButton
            v-if="previewSkill.sourceScope !== 'personal'"
            type="primary"
            @click="goToPreviewSkillManagement"
            >{{ canManageSkill(previewSkill) ? "管理" : "查看详情" }}</ElButton
          ></template
        ><ElButton @click="closeSkillPreview">关闭</ElButton></template
      ></ElDialog
    >
    <SkillInstallFlowModal
      :open="installFlowOpen"
      :flow="installFlow"
      @close="closeInstallFlow"
      @completed="handleInstallFlowCompleted"
      ><template #selection
        ><ElTabs v-model="activeTab"
          ><ElTabPane label="仓库拉取" name="repo"
            ><div class="extension-toolbar">
              <ElInput
                v-model="remoteInstallForm.source"
                placeholder="owner/repo 或 HTTPS URL"
                @keyup.enter="handleListRemoteSkills"
              /><ElButton :loading="listingRemoteSkills" @click="handleListRemoteSkills"
                >拉取</ElButton
              >
            </div>
            <div v-if="repoHistory.length" class="extension-actions">
              <ElTag
                v-for="item in repoHistory"
                :key="item"
                closable
                @click="handleSelectHistory({ key: item })"
                @close="deleteHistoryItem(item)"
                >{{ item }}</ElTag
              ><ElButton text @click="clearAllHistory">清空历史</ElButton>
            </div>
            <ElInput v-model="repoFilterKeyword" placeholder="筛选仓库技能" clearable />
            <div class="extension-actions">
              <ElButton text @click="handleRepoSelectAll">全选</ElButton
              ><ElButton text @click="handleRepoSelectNone">清空</ElButton
              ><ElButton text @click="handleRepoSelectInvert">反选</ElButton>
            </div>
            <div class="extension-selection-list">
              <div
                v-for="item in filteredRepoSkills"
                :key="item.name"
                class="extension-selection-row"
              >
                <ElCheckbox
                  :model-value="selectedRepoSkills.includes(item.name)"
                  @change="(checked) => handleToggleRepoSkill(item.name, checked)"
                />
                <div>
                  <strong>{{ item.name }}</strong>
                  <p>{{ item.description }}</p>
                </div>
              </div>
            </div></ElTabPane
          ><ElTabPane label="全局搜索" name="search"
            ><div class="extension-toolbar">
              <ElInput
                v-model="searchKeyword"
                placeholder="搜索远程技能"
                @keyup.enter="handleSearchRemoteSkills"
              /><ElButton :loading="searchingRemoteSkills" @click="handleSearchRemoteSkills"
                >搜索</ElButton
              >
            </div>
            <div class="extension-actions">
              <ElButton text @click="handleSearchSelectAll">全选</ElButton
              ><ElButton text @click="handleSearchSelectNone">清空</ElButton
              ><ElButton text @click="handleSearchSelectInvert">反选</ElButton>
            </div>
            <div class="extension-selection-list">
              <div
                v-for="item in searchedSkills"
                :key="`${item.source}:${item.name}`"
                class="extension-selection-row"
              >
                <ElCheckbox
                  :model-value="isSearchSkillSelected(item)"
                  @change="(checked) => handleToggleSearchSkill(item, checked)"
                />
                <div>
                  <strong>{{ item.name }}</strong
                  ><small>{{ item.source }}</small>
                  <p>{{ item.description }}</p>
                </div>
              </div>
            </div></ElTabPane
          ></ElTabs
        ></template
      ><template #selection-footer
        ><span>{{ remoteSelectionSummary }}</span
        ><ElButton @click="closeInstallFlow">取消</ElButton
        ><ElButton
          type="primary"
          :disabled="
            activeTab === 'repo' ? !selectedRepoSkills.length : !selectedSearchSkills.length
          "
          @click="startInstallRemoteSkills"
          >解析并确认</ElButton
        ></template
      ></SkillInstallFlowModal
    >
  </div>
</template>
<script setup>
import MarkdownPreview from "./MarkdownPreview.vue";
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { message, Modal } from "./support";

import { skillApi } from "@/api/module_ai/extensions/skill_api";
import SkillInstallFlowModal from "./SkillInstallFlowModal.vue";
import { formatExtensionCardTitle } from "./support";
import { getShareConfigLabel } from "./support";

const RECOMMENDED_SUITES = [
  {
    id: "minimax-office-skills",
    name: "MiniMax 办公文档套件",
    provider: "MiniMax-AI",
    description:
      "MiniMax 开源的办公文档 Skills 合集，覆盖 DOCX、PDF、XLSX 与 PPTX 演示文稿的创建与格式化。",
    source: "https://modelscope.cn/collections/MiniMax/MiniMax-Office-skills",
    skills: [
      {
        slug: "pptx-generator",
        name: "pptx-generator",
        description:
          "生成、编辑和阅读 PowerPoint 演示文稿。使用 PptxGenJS 从头开始创建，通过 XML 工作流编辑现有的 PPTX，或使用 markitdown 提取文本。",
      },
      {
        slug: "minimax-docx",
        name: "minimax-docx",
        description:
          "使用 OpenXML SDK（.NET）进行专业的 DOCX 文档创建、编辑和格式化，支持模板应用与 XSD 验证门控检查。",
      },
      {
        slug: "minimax-xlsx",
        name: "minimax-xlsx",
        description:
          "创建、读取、分析、编辑或验证 Excel/电子表格文件，支持公式重算校验与专业财务格式标准。",
      },
      {
        slug: "minimax-pdf",
        name: "minimax-pdf",
        description: "高视觉质量与设计感的 PDF 生成、表单字段填写、样式转换与专业打印级文档排版。",
      },
    ],
  },
  {
    id: "skill-builder-suite",
    name: "Skill 能力与进化套件",
    provider: "Community",
    description: "用于 Agent 技能发现、创建、评测调优与自主进化的核心工具合集。",
    skills: [
      {
        slug: "skill-creator",
        name: "skill-creator",
        source: "https://modelscope.cn/skills/@anthropics/skill-creator",
        description: "创建新技能、修改与优化现有技能，并通过方差基准分析评测技能表现与调优描述。",
      },
      {
        slug: "find-skills",
        name: "find-skills",
        source: "https://modelscope.cn/skills/@vercel-labs/find-skills",
        description:
          "协助智能体根据用户需求检索并发现可安装的开源 Agent Skills，动态扩展自身能力。",
      },
      {
        slug: "self-improving-agent",
        name: "self-improving-agent",
        source: "https://github.com/zhaono1/agent-playbook",
        description: "通用自我进化技能，基于多重记忆架构从经验与错误中持续学习并自我迭代。",
      },
    ],
  },
];

const router = useRouter();

const loading = ref(false);
const importing = ref(false);
const listingRemoteSkills = ref(false);
const searchQuery = ref("");

const isBatchDeleteMode = ref(false);
const selectedCardSlugs = ref([]);
const togglingSkillSlugs = ref([]);

const skills = ref([]);
const skillPreviewVisible = ref(false);
const previewSkill = ref(null);
const skillPreviewMarkdown = ref("");
const skillPreviewLoading = ref(false);
const skillPreviewError = ref("");
const deletingPreviewSkill = ref(false);
let previewRequestSeq = 0;
const installFlowOpen = ref(false);
const installFlow = ref(null);

const activeTab = ref("repo"); // 'repo' 或 'search'

const remoteInstallForm = reactive({
  source: "https://modelscope.cn/collections/MiniMax/MiniMax-Office-skills",
  skills: [],
});
const remoteSkillOptions = ref([]);
const repoFilterKeyword = ref("");
const selectedRepoSkills = ref([]);

const searchKeyword = ref("");
const searchingRemoteSkills = ref(false);
const searchedSkills = ref([]);
const selectedSearchSkills = ref([]);

const remoteSelectionSummary = computed(() => {
  if (activeTab.value === "repo") {
    if (!remoteSkillOptions.value.length) return "请先拉取仓库中的 Skill";
    return `已选 ${selectedRepoSkills.value.length} / 共发现 ${remoteSkillOptions.value.length} 个 Skill`;
  }

  if (!searchedSkills.value.length) return "请输入关键词查找 Skill";
  return `已选 ${selectedSearchSkills.value.length} / 共找到 ${searchedSkills.value.length} 个 Skill`;
});

const repoHistory = ref([]);

const matchesSearch = (skill) => {
  if (!searchQuery.value) return true;
  const q = searchQuery.value.toLowerCase();
  const text = [
    skill.name,
    skill.slug,
    skill.description,
    ...(skill.skills || []).flatMap((item) => [item.name, item.slug, item.description]),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return text.includes(q);
};

const installedSkillCards = computed(() =>
  (skills.value || []).map((skill) => ({
    ...skill,
    sourceType: skill.source_type || "upload",
    sourceScope: skill.source_scope,
  }))
);

const installedPersonalSkillKeys = computed(() => {
  const keys = new Set();
  installedSkillCards.value.forEach((skill) => {
    if (skill.sourceScope !== "personal") return;
    const identifiers = [skill.slug, skill.name];
    identifiers.forEach((value) => {
      if (value) keys.add(String(value).toLowerCase());
    });
  });
  return keys;
});

const recommendedSuiteCards = computed(() =>
  RECOMMENDED_SUITES.map((suite) => ({ ...suite, isSuite: true }))
);

const filteredInstalledSkills = computed(() => installedSkillCards.value.filter(matchesSearch));
const skillGroups = computed(() => [
  {
    key: "recommended",
    title: "推荐",
    skills: isBatchDeleteMode.value ? [] : recommendedSuiteCards.value.filter(matchesSearch),
  },
  {
    key: "personal",
    title: "个人技能",
    skills: isBatchDeleteMode.value
      ? []
      : filteredInstalledSkills.value.filter((skill) => skill.sourceScope === "personal"),
  },
  {
    key: "builtin",
    title: "内置",
    skills: filteredInstalledSkills.value.filter((skill) => skill.sourceType === "builtin"),
  },
  {
    key: "uploaded",
    title: "共享",
    skills: filteredInstalledSkills.value.filter(
      (skill) => skill.sourceType !== "builtin" && skill.sourceScope !== "personal"
    ),
  },
]);
const visibleSkillGroups = computed(() => skillGroups.value.filter((group) => group.skills.length));
const filteredDeletableSkills = computed(() =>
  filteredInstalledSkills.value.filter(
    (skill) =>
      canManageSkill(skill) && skill.sourceType !== "builtin" && skill.sourceScope !== "personal"
  )
);
const canDeletePreviewSkill = computed(
  () =>
    !!previewSkill.value &&
    canManageSkill(previewSkill.value) &&
    previewSkill.value.sourceType !== "builtin"
);

// 仓库拉取的技能列表过滤
const filteredRepoSkills = computed(() => {
  if (!repoFilterKeyword.value.trim()) return remoteSkillOptions.value;
  const kw = repoFilterKeyword.value.trim().toLowerCase();
  return remoteSkillOptions.value.filter(
    (item) =>
      item.name.toLowerCase().includes(kw) ||
      (item.description && item.description.toLowerCase().includes(kw))
  );
});

// 批量选择/反选/清空管理
const handleRepoSelectAll = () => {
  selectedRepoSkills.value = filteredRepoSkills.value.map((item) => item.name);
};
const handleRepoSelectNone = () => {
  selectedRepoSkills.value = [];
};
const handleRepoSelectInvert = () => {
  const currentSelected = new Set(selectedRepoSkills.value);
  const newSelected = [];
  filteredRepoSkills.value.forEach((item) => {
    if (!currentSelected.has(item.name)) {
      newSelected.push(item.name);
    }
  });
  selectedRepoSkills.value = newSelected;
};

const handleSearchSelectAll = () => {
  selectedSearchSkills.value = [...searchedSkills.value];
};
const handleSearchSelectNone = () => {
  selectedSearchSkills.value = [];
};
const handleSearchSelectInvert = () => {
  const newSelected = [];
  searchedSkills.value.forEach((item) => {
    const isSelected = selectedSearchSkills.value.some(
      (s) => s.name === item.name && s.source === item.source
    );
    if (!isSelected) {
      newSelected.push(item);
    }
  });
  selectedSearchSkills.value = newSelected;
};

const handleToggleRepoSkill = (name, checked) => {
  if (checked) {
    if (!selectedRepoSkills.value.includes(name)) {
      selectedRepoSkills.value.push(name);
    }
  } else {
    selectedRepoSkills.value = selectedRepoSkills.value.filter((n) => n !== name);
  }
};

const isSearchSkillSelected = (item) =>
  selectedSearchSkills.value.some(
    (skill) => skill.name === item.name && skill.source === item.source
  );

const handleToggleSearchSkill = (item, checked) => {
  if (checked) {
    const isExist = selectedSearchSkills.value.some(
      (s) => s.name === item.name && s.source === item.source
    );
    if (!isExist) {
      selectedSearchSkills.value.push(item);
    }
  } else {
    selectedSearchSkills.value = selectedSearchSkills.value.filter(
      (s) => !(s.name === item.name && s.source === item.source)
    );
  }
};

/** 返回 Skill 共享范围的简短展示文案。 */
const getSkillShareLabel = (skill) => getShareConfigLabel(skill?.share_config);

const skillCardTags = (skill) => {
  if (skill.sourceScope === "personal") {
    return [
      { name: "个人技能", color: "gray" },
      ...(skill.overrides_shared ? [{ name: "覆盖共享版本", color: "orange" }] : []),
    ];
  }
  return [
    { name: getSkillShareLabel(skill), color: "gray" },
    ...(skill.shadowed_by_personal ? [{ name: "已被个人版本覆盖", color: "orange" }] : []),
  ];
};

const canManageSkill = (skill) => skill?.can_manage !== false;
const isSkillToggling = (slug) => togglingSkillSlugs.value.includes(slug);
const navigateToDetail = (skill) => {
  if (skill?.sourceScope === "personal") return;
  router.push({ path: `/ai/extensions/skill/${encodeURIComponent(skill.slug)}` });
};

const closeSkillPreview = () => {
  skillPreviewVisible.value = false;
};

const openSkillPreview = async (skill) => {
  if (!skill?.slug) return;
  const requestSeq = ++previewRequestSeq;
  previewSkill.value = skill;
  skillPreviewMarkdown.value = "";
  skillPreviewError.value = "";
  skillPreviewLoading.value = true;
  skillPreviewVisible.value = true;
  try {
    const result =
      skill.sourceScope === "personal"
        ? await skillApi.getPersonalSkillFile(skill.slug, "SKILL.md")
        : await skillApi.getSkillFile(skill.slug, "SKILL.md");
    if (requestSeq !== previewRequestSeq || previewSkill.value?.slug !== skill.slug) return;
    skillPreviewMarkdown.value = result?.data?.content || "";
  } catch (error) {
    if (requestSeq !== previewRequestSeq || previewSkill.value?.slug !== skill.slug) return;
    skillPreviewError.value =
      error?.response?.data?.detail || error.message || "读取 SKILL.md 失败";
  } finally {
    if (requestSeq === previewRequestSeq) skillPreviewLoading.value = false;
  }
};

const goToPreviewSkillManagement = () => {
  if (!previewSkill.value) return;
  navigateToDetail(previewSkill.value);
  closeSkillPreview();
};

const handleCardClick = (skill) => {
  if (isBatchDeleteMode.value) {
    handleToggleCardSelect(skill.slug);
  } else {
    openSkillPreview(skill);
  }
};

const handleToggleCardSelect = (slug) => {
  const target = installedSkillCards.value.find(
    (skill) => skill.slug === slug && skill.sourceScope !== "personal"
  );
  if (!canManageSkill(target) || target?.sourceType === "builtin") return;
  const idx = selectedCardSlugs.value.indexOf(slug);
  if (idx > -1) {
    selectedCardSlugs.value.splice(idx, 1);
  } else {
    selectedCardSlugs.value.push(slug);
  }
};

const handleToggleSkillEnabled = async (skill) => {
  if (!skill || !canManageSkill(skill) || isSkillToggling(skill.slug)) return;
  const enabled = skill.enabled === false;
  togglingSkillSlugs.value.push(skill.slug);
  try {
    const result = await skillApi.updateSkillEnabled(skill.slug, enabled);
    const updatedSkill = result?.data;
    const index = skills.value.findIndex(
      (item) => item.slug === skill.slug && item.source_scope !== "personal"
    );
    if (updatedSkill && index > -1) {
      skills.value[index] = updatedSkill;
    } else {
      await fetchSkills();
    }
    if (previewSkill.value?.slug === skill.slug) {
      previewSkill.value = updatedSkill
        ? { ...updatedSkill, sourceType: updatedSkill.source_type || "upload" }
        : { ...previewSkill.value, enabled };
    }
    message.success(`Skill 已${enabled ? "启用" : "禁用"}`);
  } catch (error) {
    message.error(error?.response?.data?.detail || error.message || "更新 Skill 启用状态失败");
  } finally {
    togglingSkillSlugs.value = togglingSkillSlugs.value.filter((slug) => slug !== skill.slug);
  }
};

const handlePreviewToggle = () => {
  if (!previewSkill.value) return;
  handleToggleSkillEnabled(previewSkill.value);
};

const confirmDeletePreviewSkill = () => {
  const target = previewSkill.value;
  if (!target || !canDeletePreviewSkill.value || deletingPreviewSkill.value) return;

  Modal.confirm({
    title: `卸载 ${target.name || target.slug}`,
    content:
      target.sourceScope === "personal"
        ? "卸载后会删除个人 Skill；如有同名共享版本，Agent 将恢复使用共享版本。"
        : "卸载后会删除该 Skill 的数据库记录和本地文件，操作不可恢复。",
    okText: "卸载",
    okType: "danger",
    cancelText: "取消",
    async onOk() {
      deletingPreviewSkill.value = true;
      try {
        if (target.sourceScope === "personal") {
          await skillApi.deletePersonalSkill(target.slug);
        } else {
          await skillApi.deleteSkill(target.slug);
        }
        message.success("Skill 已卸载");
        closeSkillPreview();
        previewSkill.value = null;
        await fetchSkills();
      } catch (error) {
        message.error(error?.response?.data?.detail || error.message || "卸载 Skill 失败");
      } finally {
        deletingPreviewSkill.value = false;
      }
    },
  });
};

const handleBatchSelectAll = () => {
  selectedCardSlugs.value = filteredDeletableSkills.value.map((skill) => skill.slug);
};

const handleBatchSelectNone = () => {
  selectedCardSlugs.value = [];
};

const handleBatchSelectInvert = () => {
  const currentSet = new Set(selectedCardSlugs.value);
  selectedCardSlugs.value = filteredDeletableSkills.value
    .filter((skill) => !currentSet.has(skill.slug))
    .map((skill) => skill.slug);
};

const exitBatchDeleteMode = () => {
  isBatchDeleteMode.value = false;
  selectedCardSlugs.value = [];
};

const handleBatchDelete = () => {
  const deletableSlugs = selectedCardSlugs.value.filter((slug) => {
    const target = installedSkillCards.value.find(
      (skill) => skill.slug === slug && skill.sourceScope !== "personal"
    );
    return (
      canManageSkill(target) &&
      target?.sourceType !== "builtin" &&
      target?.sourceScope !== "personal"
    );
  });
  if (deletableSlugs.length === 0) return;

  Modal.confirm({
    title: "确定要批量删除选中的技能吗？",
    content: `您已选中了 ${deletableSlugs.length} 个技能。该操作将从数据库和物理磁盘中彻底删除这些技能包，且不可恢复！`,
    okText: "确定删除",
    okType: "danger",
    cancelText: "取消",
    onOk: async () => {
      loading.value = true;
      try {
        const res = await skillApi.deleteSkillsBatch(deletableSlugs);
        const results = res?.data || [];
        const successList = results.filter((r) => r.success);
        const failList = results.filter((r) => !r.success);

        if (failList.length === 0) {
          message.success(`批量删除成功，已删除 ${successList.length} 个技能`);
        } else {
          message.warning(
            `批量删除完成：成功 ${successList.length} 个，失败 ${failList.length} 个`
          );
        }

        exitBatchDeleteMode();
        await fetchSkills();
      } catch (error) {
        message.error(error?.response?.data?.detail || error.message || "批量删除失败");
      } finally {
        loading.value = false;
      }
    },
  });
};

const fetchSkills = async ({ refreshPersonal = false } = {}) => {
  loading.value = true;
  try {
    const skillResult = await skillApi.listSkillCards({ refreshPersonal });
    skills.value = skillResult?.data || [];
  } catch {
    message.error("加载失败");
  } finally {
    loading.value = false;
  }
};

const beforeSkillUpload = (file) => {
  const lower = file.name.toLowerCase();
  if (!lower.endsWith(".zip") && lower !== "skill.md") {
    message.error("仅支持上传 .zip 文件或 SKILL.md 文件");
    return false;
  }
  return true;
};

const openInstallFlow = (flow) => {
  installFlow.value = flow;
  installFlowOpen.value = true;
};

const resetRemoteSelection = () => {
  selectedRepoSkills.value = [];
  selectedSearchSkills.value = [];
  remoteSkillOptions.value = [];
  searchedSkills.value = [];
  repoFilterKeyword.value = "";
  searchKeyword.value = "";
};

const closeInstallFlow = () => {
  const wasRemoteFlow = installFlow.value?.kind === "remote";
  installFlowOpen.value = false;
  installFlow.value = null;
  if (wasRemoteFlow) resetRemoteSelection();
};

const openRecommendedSuite = (suite) => {
  openInstallFlow({
    kind: "suite",
    suite,
    installedSlugs: [...installedPersonalSkillKeys.value],
  });
};

const handleInstallFlowCompleted = async ({ success, failed }) => {
  if (failed === 0) message.success(`已添加 ${success} 个 Skill`);
  else message.warning(`安装完成：成功 ${success} 个，失败 ${failed} 个`);
  await fetchSkills();
};

const handleImportUpload = async ({ file, onSuccess, onError }) => {
  importing.value = true;
  try {
    const result = await skillApi.prepareSkillUpload(file);
    openInstallFlow({
      kind: "draft",
      title: `安装 ${file.name}`,
      description: "检查 Skill 依赖与生效范围，然后完成安装。",
      drafts: [result?.data],
    });
    onSuccess?.(result);
  } catch (e) {
    message.error(e?.response?.data?.detail || e.message || "解析 Skill 失败");
    onError?.(e);
  } finally {
    importing.value = false;
  }
};

const handleOpenRemoteInstall = () => {
  resetRemoteSelection();
  openInstallFlow({
    kind: "remote",
    title: "远程安装 Skill",
    description: "按仓库拉取或全局搜索，选择需要安装的 Skill。",
  });
};

const rememberRemoteSource = (source) => {
  let history = [...repoHistory.value];
  history = history.filter((item) => item !== source);
  history.unshift(source);
  if (history.length > 10) {
    history = history.slice(0, 10);
  }
  repoHistory.value = history;
  localStorage.setItem("yuxi_remote_repo_history", JSON.stringify(history));
};

const handleListRemoteSkills = async () => {
  const source = remoteInstallForm.source.trim();
  if (!source) {
    message.warning("请输入来源仓库");
    return;
  }
  listingRemoteSkills.value = true;
  try {
    const result = await skillApi.listRemoteSkills(source);
    remoteSkillOptions.value = result?.data || [];
    selectedRepoSkills.value =
      remoteSkillOptions.value.length === 1 ? [remoteSkillOptions.value[0].name] : [];
    if (!remoteSkillOptions.value.length) {
      message.warning("未发现可安装的 Skills");
      return;
    }
    if (remoteSkillOptions.value.length === 1) {
      message.success("已发现 1 个 Skill，已自动选中");
    } else {
      message.success(`已发现 ${remoteSkillOptions.value.length} 个 Skills`);
    }

    rememberRemoteSource(source);
  } catch (error) {
    message.error(error?.response?.data?.detail || error.message || "获取远程 Skills 失败");
  } finally {
    listingRemoteSkills.value = false;
  }
};

const loadHistory = () => {
  try {
    const raw = localStorage.getItem("yuxi_remote_repo_history");
    if (raw) {
      repoHistory.value = JSON.parse(raw);
    }
  } catch (e) {
    console.error("Failed to load repo history", e);
  }
};

const deleteHistoryItem = (item) => {
  repoHistory.value = repoHistory.value.filter((h) => h !== item);
  localStorage.setItem("yuxi_remote_repo_history", JSON.stringify(repoHistory.value));
};

const clearAllHistory = () => {
  repoHistory.value = [];
  localStorage.removeItem("yuxi_remote_repo_history");
  message.success("历史记录已清空");
};

const handleSelectHistory = ({ key }) => {
  if (key === "clear-all-history") {
    clearAllHistory();
    return;
  }
  remoteInstallForm.source = key;
};

const handleSearchRemoteSkills = async () => {
  const query = searchKeyword.value.trim();
  if (!query) {
    message.warning("请输入搜索关键字");
    return;
  }
  searchingRemoteSkills.value = true;
  try {
    const result = await skillApi.searchRemoteSkills(query);
    searchedSkills.value = result?.data || [];
    selectedSearchSkills.value = searchedSkills.value.length === 1 ? [...searchedSkills.value] : [];
    if (!searchedSkills.value.length) {
      message.warning("未搜索到相关的 Skills");
    } else if (searchedSkills.value.length === 1) {
      message.success("搜索到 1 个 Skill，已自动选中");
    } else {
      message.success(`搜索到 ${searchedSkills.value.length} 个 Skills`);
    }
  } catch (error) {
    message.error(error?.response?.data?.detail || error.message || "搜索远程 Skills 失败");
  } finally {
    searchingRemoteSkills.value = false;
  }
};

const startInstallRemoteSkills = () => {
  const requests = [];
  if (activeTab.value === "repo") {
    requests.push({
      source: remoteInstallForm.source.trim(),
      skills: [...selectedRepoSkills.value],
      skillDetails: remoteSkillOptions.value
        .filter((item) => selectedRepoSkills.value.includes(item.name))
        .map((item) => ({ ...item, slug: item.name })),
    });
  } else {
    const groups = new Map();
    selectedSearchSkills.value.forEach((item) => {
      if (!groups.has(item.source)) groups.set(item.source, []);
      groups.get(item.source).push(item);
    });
    groups.forEach((items, source) => {
      requests.push({
        source,
        skills: items.map((item) => item.name),
        skillDetails: items.map((item) => ({ ...item, slug: item.name })),
      });
    });
  }

  openInstallFlow({
    kind: "remote",
    title: "远程安装 Skill",
    description: `${requests.length} 个来源 · ${requests.reduce((total, item) => total + item.skills.length, 0)} 个 Skill`,
    requests,
  });
};

watch(activeTab, () => {
  selectedRepoSkills.value = [];
  selectedSearchSkills.value = [];
});

onMounted(() => {
  fetchSkills();
  loadHistory();
});

defineExpose({
  fetchSkills,
  handleImportUpload,
  openRemoteInstallModal: handleOpenRemoteInstall,
  loading,
});
</script>
