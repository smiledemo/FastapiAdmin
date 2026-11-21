<template>
  <div>
    <ElAlert
      v-if="hasManageScopeViolation"
      type="warning"
      :closable="false"
      title="管理权限范围大于读取权限范围，请调整后保存"
    />
    <section v-for="scope in scopeOptions" :key="scope.key" class="extension-scope">
      <div class="extension-toolbar">
        <h4>{{ scope.title }}</h4>
        <ElSwitch
          v-if="scope.key !== 'read_scope' || !requireReadScope"
          :model-value="Boolean(scopes[scope.key])"
          :disabled="disabled"
          @change="(enabled) => toggleScope(scope.key, enabled)"
        />
      </div>
      <template v-if="scopes[scope.key]"
        ><ElRadioGroup
          :model-value="scopes[scope.key].access_level"
          :disabled="disabled"
          @change="(level) => setAccessLevel(scope.key, level)"
          ><ElRadioButton
            v-for="option in shareModeOptions"
            :key="option.value"
            :value="option.value"
            >{{ option.title }}</ElRadioButton
          ></ElRadioGroup
        ><ElSelect
          v-if="scopes[scope.key].access_level === 'department'"
          v-model="scopes[scope.key].department_ids"
          multiple
          filterable
          :disabled="disabled"
          placeholder="选择部门"
          ><ElOption
            v-for="item in departmentOptions"
            :key="item.value"
            :label="item.label"
            :value="item.value" /></ElSelect
        ><ElSelect
          v-if="scopes[scope.key].access_level === 'user'"
          v-model="scopes[scope.key].user_uids"
          multiple
          filterable
          :disabled="disabled"
          placeholder="选择用户"
          ><ElOption
            v-for="item in userOptions"
            :key="item.value"
            :label="item.label"
            :value="item.value" /></ElSelect
      ></template>
    </section>
    <ElAlert
      v-if="disabled && disabledReason"
      :title="disabledReason"
      type="info"
      :closable="false"
    />
  </div>
</template>
<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import {
  OfficeBuilding as Building2,
  Location as Globe,
  User as Users,
} from "@element-plus/icons-vue";
import { useUserStore } from "./support";
import { apiGet } from "@/api/module_ai/extensions/base";

const userStore = useUserStore();
const departments = ref([]);
const users = ref([]);
const syncingFromProps = ref(false);

const props = defineProps({
  modelValue: {
    type: Object,
    required: true,
    default: () => ({
      version: 2,
      read_scope: { access_level: "global", department_ids: [], user_uids: [] },
      manage_scope: null,
    }),
  },
  autoSelectUserDept: { type: Boolean, default: false },
  disabled: { type: Boolean, default: false },
  disabledReason: { type: String, default: "" },
  requireReadScope: { type: Boolean, default: false },
  allowedAccessLevels: {
    type: Array,
    default: () => ["global", "department", "user"],
  },
});

const emit = defineEmits(["update:modelValue"]);

const scopeOptions = [
  { key: "read_scope", title: "读取权限" },
  { key: "manage_scope", title: "共享管理权限（包含读取权限）" },
];

const baseShareModeOptions = [
  { value: "global", title: "全局共享", description: "所有用户都可以访问", icon: Globe },
  {
    value: "department",
    title: "部门共享",
    description: "选中的部门成员可以访问",
    icon: Building2,
  },
  { value: "user", title: "指定人", description: "选中的用户可以访问", icon: Users },
];

const scopes = reactive({ read_scope: null, manage_scope: null });

const currentDepartmentId = computed(() =>
  userStore.departmentId ? Number(userStore.departmentId) : null
);
const currentUserUid = computed(() => userStore.uid || "");
const normalizedAllowedAccessLevels = computed(() => {
  const allowed = props.allowedAccessLevels.filter((level) =>
    ["global", "department", "user"].includes(level)
  );
  return allowed.length ? allowed : ["global"];
});
const shareModeOptions = computed(() =>
  baseShareModeOptions.filter((option) =>
    normalizedAllowedAccessLevels.value.includes(option.value)
  )
);

const createScope = (scope) => ({
  access_level: scope?.access_level || "global",
  department_ids: Array.from(
    new Set((scope?.department_ids || []).map(Number).filter(Number.isFinite))
  ),
  user_uids: Array.from(
    new Set((scope?.user_uids || []).map((uid) => String(uid).trim()).filter(Boolean))
  ),
});

const normalizeScope = (scope, { includeCurrent = false } = {}) => {
  if (!scope) return null;
  const normalized = createScope(scope);
  if (!normalizedAllowedAccessLevels.value.includes(normalized.access_level)) {
    normalized.access_level = normalizedAllowedAccessLevels.value[0];
  }
  if (normalized.access_level === "global") {
    normalized.department_ids = [];
    normalized.user_uids = [];
  } else if (normalized.access_level === "department") {
    normalized.user_uids = [];
    if (
      includeCurrent &&
      currentDepartmentId.value &&
      !normalized.department_ids.includes(currentDepartmentId.value)
    ) {
      normalized.department_ids.unshift(currentDepartmentId.value);
    }
  } else {
    normalized.department_ids = [];
    if (
      includeCurrent &&
      currentUserUid.value &&
      !normalized.user_uids.includes(currentUserUid.value)
    ) {
      normalized.user_uids.unshift(currentUserUid.value);
    }
  }
  return normalized;
};

const isManageScopeWithinRead = (manageScope, readScope = scopes.read_scope) => {
  if (!manageScope || !readScope || readScope.access_level === "global") return true;
  if (manageScope.access_level !== readScope.access_level) return false;
  if (readScope.access_level === "user") {
    return (
      manageScope.access_level === "user" &&
      manageScope.user_uids.every((uid) => readScope.user_uids.includes(uid))
    );
  }
  if (manageScope.access_level === "department") {
    return manageScope.department_ids.every((id) => readScope.department_ids.includes(id));
  }
  return true;
};

const initConfig = () => {
  syncingFromProps.value = true;
  const source = props.modelValue || {};
  const isV2 = source.version === 2;
  const readScope = isV2 ? source.read_scope : source;
  scopes.read_scope = normalizeScope(readScope, { includeCurrent: props.autoSelectUserDept });
  scopes.manage_scope = normalizeScope(isV2 ? source.manage_scope : null);
  const hadMissingRequiredRead = props.requireReadScope && !scopes.read_scope;
  if (hadMissingRequiredRead) {
    scopes.read_scope = normalizeScope({ access_level: "global" });
  }
  nextTick(() => {
    syncingFromProps.value = false;
    if (hadMissingRequiredRead) emitConfig();
  });
};

const emitConfig = () => {
  emit("update:modelValue", {
    version: 2,
    read_scope: normalizeScope(scopes.read_scope),
    manage_scope: normalizeScope(scopes.manage_scope),
  });
};

const toggleScope = (scopeKey, enabled) => {
  if (props.disabled) return;
  const defaultManageLevel = scopes.read_scope?.access_level || "global";
  scopes[scopeKey] = enabled
    ? normalizeScope({ access_level: scopeKey === "read_scope" ? "global" : defaultManageLevel })
    : null;
};

const setAccessLevel = (scopeKey, accessLevel) => {
  if (
    props.disabled ||
    !scopes[scopeKey] ||
    !normalizedAllowedAccessLevels.value.includes(accessLevel)
  )
    return;
  scopes[scopeKey].access_level = accessLevel;
  scopes[scopeKey] = normalizeScope(scopes[scopeKey], {
    includeCurrent: scopeKey === "read_scope" && props.autoSelectUserDept,
  });
};

const departmentOptions = computed(() =>
  departments.value.map((dept) => ({
    label: dept.name,
    value: Number(dept.id),
  }))
);
const userOptions = computed(() =>
  users.value.map((user) => ({
    label: user.department_name ? `${user.username}（${user.department_name}）` : user.username,
    value: user.uid,
    department_id: user.department_id,
  }))
);

const loadAccessOptions = async () => {
  if (!userStore.isAdmin) {
    users.value = [{ uid: userStore.uid, username: "自己", department_id: userStore.departmentId }];
    return;
  }
  try {
    const result = await apiGet("/api/system/skills/access-options");
    departments.value = result.data.departments;
    users.value = result.data.users;
  } catch (error) {
    console.error("加载共享范围选项失败:", error);
  }
};

watch(() => props.modelValue, initConfig, { deep: true });
watch(normalizedAllowedAccessLevels, initConfig);
watch(
  scopes,
  () => {
    if (!syncingFromProps.value) emitConfig();
  },
  { deep: true }
);

const validateScope = (scope, title) => {
  if (!scope || scope.access_level === "global") return { valid: true, message: "" };
  if (scope.access_level === "department" && !scope.department_ids.length) {
    return { valid: false, message: `${title}至少需要选择一个部门` };
  }
  if (scope.access_level === "user" && !scope.user_uids.length) {
    return { valid: false, message: `${title}至少需要选择一个用户` };
  }
  return { valid: true, message: "" };
};

const validate = () => {
  const readResult = validateScope(scopes.read_scope, "读取权限");
  if (!readResult.valid) return readResult;
  const manageResult = validateScope(scopes.manage_scope, "管理权限");
  if (!manageResult.valid) return manageResult;
  if (!isManageScopeWithinRead(scopes.manage_scope)) {
    return { valid: false, message: "管理权限必须包含在读取权限范围内" };
  }
  return manageResult;
};

const hasManageScopeViolation = computed(() =>
  Boolean(scopes.manage_scope && !isManageScopeWithinRead(scopes.manage_scope))
);

onMounted(() => {
  initConfig();
  loadAccessOptions();
});

defineExpose({ scopes, validate });
</script>
