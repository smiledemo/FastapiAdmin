<template>
  <FaDrawer
    v-model="drawerVisible"
    :title="'【' + kbName + '】共享配置'"
    direction="rtl"
    size="520px"
  >
    <div v-loading="loading" class="share-config-content">
      <p class="share-tip">
        统一维护知识库的共享权限。读权限控制可见范围，管理权限控制可编辑范围。不同共享等级独立配置。
      </p>

      <template v-for="scope in SCOPES" :key="scope.key">
        <ElCard class="scope-card" shadow="never">
          <template #header>
            <div class="scope-header">
              <span class="scope-title">{{ scope.label }}</span>
              <ElTag size="small" type="info">{{ scope.desc }}</ElTag>
            </div>
          </template>

          <ElForm label-width="100px" label-position="right">
            <ElFormItem label="共享等级">
              <ElRadioGroup v-model="form[scope.key].access_level">
                <ElRadio v-for="opt in accessLevelOptions" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </ElRadio>
              </ElRadioGroup>
            </ElFormItem>

            <template v-if="form[scope.key].access_level === 'custom'">
              <ElFormItem label="共享部门">
              <ElTreeSelect
                v-model="form[scope.key].department_ids"
                :data="deptTreeOptions"
                :props="treeSelectProps"
                multiple
                show-checkbox
                check-strictly
                check-on-click-node
                filterable
                default-expand-all
                collapse-tags
                collapse-tags-tooltip
                placeholder="搜索或选择部门"
                :render-after-expand="false"
                class="w-full"
              />
              </ElFormItem>

              <ElFormItem label="指定人员">
              <ElTreeSelect
                v-model="userTreeSelection[scope.key]"
                :data="userTreeOptions"
                :props="treeSelectProps"
                multiple
                show-checkbox
                check-on-click-node
                filterable
                default-expand-all
                collapse-tags
                collapse-tags-tooltip
                placeholder="搜索部门、姓名或账号"
                :render-after-expand="false"
                class="w-full"
                @check="(_data: unknown, checked: UserTreeCheckState) => handleUserTreeCheck(scope.key, checked)"
              >
                <template #default="{ data }">
                  <span class="user-tree-node" :class="`user-tree-node--${data.type}`">
                    <span class="user-tree-node__type">{{ data.type === "department" ? "部门" : "人员" }}</span>
                    <span>{{ data.label }}</span>
                  </span>
                </template>
              </ElTreeSelect>
              <div class="selector-hint">勾选部门会自动选择该部门及下级部门内的全部人员</div>
              </ElFormItem>
            </template>

            <ElFormItem v-if="form[scope.key].access_level === 'global'" label=" ">
              <span class="global-hint">所有人员均拥有该权限</span>
            </ElFormItem>
          </ElForm>
        </ElCard>
      </template>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <ElButton @click="handleClose">取消</ElButton>
        <ElButton type="primary" :loading="submitLoading" @click="handleSave">保存</ElButton>
      </div>
    </template>
  </FaDrawer>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from "vue";
import { ElMessage } from "element-plus";
import KnowledgeShareAPI, {
  type KnowledgeShareConfig,
  type KnowledgeShareScope,
} from "@/api/module_knowledge/knowledge_share";
import DeptAPI from "@/api/module_system/dept";
import { UserAPI, type UserInfo } from "@/api/module_system/user";

defineOptions({ name: "KnowledgeShareConfigDrawer", inheritAttrs: false });

const props = defineProps<{
  kbId: number;
  kbName: string;
}>();

const drawerVisible = defineModel<boolean>({ required: true });

const SCOPES = [
  { key: "read" as const, label: "读权限", desc: "控制可见/查阅范围" },
  { key: "manage" as const, label: "管理权限", desc: "控制编辑/管理范围" },
];

const accessLevelOptions = [
  { label: "全局共享", value: "global" },
  { label: "自定义范围", value: "custom" },
];

const emptyScope = (): KnowledgeShareScope => ({
  access_level: "global",
  department_ids: [],
  user_uids: [],
});

const form = reactive<KnowledgeShareConfig>({
  read: emptyScope(),
  manage: emptyScope(),
});

const loading = ref(false);
const submitLoading = ref(false);
interface TreeOption {
  value: number | string;
  label: string;
  disabled?: boolean;
  type?: "department" | "user";
  children?: TreeOption[];
}

interface UserTreeCheckState {
  checkedKeys: Array<string | number>;
}

const treeSelectProps = {
  value: "value",
  label: "label",
  children: "children",
  disabled: "disabled",
};

const deptTreeOptions = ref<TreeOption[]>([]);
const userTreeOptions = ref<TreeOption[]>([]);
const users = ref<UserInfo[]>([]);
const userTreeSelection = reactive<Record<(typeof SCOPES)[number]["key"], string[]>>({
  read: [],
  manage: [],
});

interface DeptLike {
  id?: number;
  name?: string;
  children?: DeptLike[];
}

/** 保留层级关系，供部门与人员树共同使用。 */
function formatDeptTree(list: DeptLike[] | undefined): TreeOption[] {
  return (list ?? [])
    .filter((item) => item.id != null && item.name != null)
    .map((item) => ({
      value: item.id as number,
      label: item.name as string,
      children: formatDeptTree(item.children),
    }));
}

function addUsersToDeptTree(depts: TreeOption[], items: UserInfo[]): TreeOption[] {
  // ref 中的数据会被 Vue 包装为 Proxy，不能直接使用 structuredClone。
  const cloneTree = (nodes: TreeOption[]): TreeOption[] =>
    nodes.map((node) => ({
      ...node,
      children: cloneTree(node.children ?? []),
    }));
  const tree = cloneTree(depts);
  const deptMap = new Map<number, TreeOption>();
  const walk = (nodes: TreeOption[]) => {
    nodes.forEach((node) => {
      if (typeof node.value === "number") {
        deptMap.set(node.value, node);
        // 使用独立节点键，避免部门 ID 混入最终保存的 user_uids。
        node.value = `dept:${node.value}`;
        node.type = "department";
      }
      walk(node.children ?? []);
    });
  };
  walk(tree);

  const unassigned: TreeOption[] = [];
  items.forEach((user) => {
    if (!user.username) return;
    const userNode: TreeOption = {
      value: `user:${user.username}`,
      label: user.name ? `${user.name} (${user.username})` : user.username,
      type: "user",
    };
    const deptId = user.dept_id ?? user.dept?.id;
    const dept = deptId != null ? deptMap.get(deptId) : undefined;
    if (dept) {
      dept.children = [...(dept.children ?? []), userNode];
    } else {
      unassigned.push(userNode);
    }
  });

  if (unassigned.length) {
    tree.push({
      value: "dept:unassigned",
      label: "未分配部门",
      type: "department",
      children: unassigned,
    });
  }
  return tree;
}

function handleUserTreeCheck(
  scope: (typeof SCOPES)[number]["key"],
  checked: UserTreeCheckState,
) {
  form[scope].user_uids = checked.checkedKeys
    .filter((key): key is string => typeof key === "string" && key.startsWith("user:"))
    .map((key) => key.slice("user:".length));
}

async function loadDeptOptions() {
  try {
    const res = await DeptAPI.listDept({});
    deptTreeOptions.value = formatDeptTree((res.data.data ?? []) as unknown as DeptLike[]);
    userTreeOptions.value = addUsersToDeptTree(deptTreeOptions.value, users.value);
  } catch (error) {
    console.error("[DeptList]", error);
  }
}

async function loadUserOptions() {
  try {
    const res = await UserAPI.listUser({ page_no: 1, page_size: 100 });
    users.value = res.data.data?.items ?? [];
    console.log(users.value)
    userTreeOptions.value = addUsersToDeptTree(deptTreeOptions.value, users.value);
  } catch (error) {
    console.error("[UserList]", error);
  }
}

async function loadShareConfig() {
  if (!props.kbId) return;
  loading.value = true;
  try {
    const res = await KnowledgeShareAPI.getKnowledgeShare(props.kbId);
    const config = res.data.data;
    if (config) {
      form.read = {
        ...emptyScope(),
        ...config.read,
        access_level: config.read.access_level === "global" ? "global" : "custom",
      };
      form.manage = {
        ...emptyScope(),
        ...config.manage,
        access_level: config.manage.access_level === "global" ? "global" : "custom",
      };
      userTreeSelection.read = form.read.user_uids.map((uid) => `user:${uid}`);
      userTreeSelection.manage = form.manage.user_uids.map((uid) => `user:${uid}`);
    }
  } catch (error) {
    console.error("[ShareConfig]", error);
  } finally {
    loading.value = false;
  }
}

async function handleSave() {
  // 前端校验，与后端一致
  for (const scope of SCOPES) {
    const cfg = form[scope.key];
    if (
      cfg.access_level === "custom" &&
      (!cfg.department_ids || cfg.department_ids.length === 0) &&
      (!cfg.user_uids || cfg.user_uids.length === 0)
    ) {
      ElMessage.warning(`【${scope.label}】自定义范围至少选择一个部门或人员`);
      return;
    }
  }
  submitLoading.value = true;
  try {
    await KnowledgeShareAPI.saveKnowledgeShare(props.kbId, {
      read: { ...form.read },
      manage: { ...form.manage },
    });
    ElMessage.success("共享配置保存成功");
    drawerVisible.value = false;
  } catch (error) {
    console.error("[SaveShare]", error);
  } finally {
    submitLoading.value = false;
  }
}

function handleClose() {
  drawerVisible.value = false;
}

onMounted(async () => {
  await Promise.all([loadDeptOptions(), loadUserOptions()]);
  await loadShareConfig();
});
</script>

<style lang="scss" scoped>
.share-config-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.share-tip {
  margin: 0;
  padding: 8px 12px;
  font-size: 12px;
  line-height: 20px;
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color-light);
  border-radius: 4px;
}

.scope-card {
  :deep(.el-card__header) {
    padding: 10px 12px;
  }

  :deep(.el-card__body) {
    padding: 12px;
  }
}

.scope-header {
  display: flex;
  align-items: center;
  gap: 8px;
}

.scope-title {
  font-weight: 600;
}

.global-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.user-tree-node {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;

  &__type {
    flex: 0 0 auto;
    padding: 1px 5px;
    font-size: 11px;
    line-height: 16px;
    color: var(--el-color-primary);
    background: var(--el-color-primary-light-9);
    border-radius: 3px;
  }

  &--user .user-tree-node__type {
    color: var(--el-color-success);
    background: var(--el-color-success-light-9);
  }
}

.selector-hint {
  margin-top: 6px;
  font-size: 12px;
  line-height: 18px;
  color: var(--el-text-color-secondary);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
