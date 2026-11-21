import { ElMessage, ElMessageBox } from "element-plus";
import { useUserStore as useSystemUserStore } from "@/store/modules/user.store";
export const message = ElMessage;
export const Modal = {
  confirm(options) {
    ElMessageBox.confirm(options.content, options.title, {
      confirmButtonText: options.okText || "确定",
      cancelButtonText: options.cancelText || "取消",
      type: options.okType === "danger" ? "warning" : "info",
      beforeClose: async (action, instance, done) => {
        if (action !== "confirm") return done();
        instance.confirmButtonLoading = true;
        try {
          await options.onOk?.();
          done();
        } finally {
          instance.confirmButtonLoading = false;
        }
      },
    }).catch(() => {});
  },
};
export function useUserStore() {
  const store = useSystemUserStore();
  return {
    get uid() {
      return String(store.info.id || "");
    },
    get departmentId() {
      return store.info.dept_id;
    },
    get isAdmin() {
      return Boolean(    
        store.info.is_superuser ||
        store.info.roles?.some(
          (role) =>
            ["ADMIN", "SUPER_ADMIN"].includes(String(role.code).toUpperCase()) &&
            role.status === 0 &&
            !role.is_deleted
        )
      );
    },
  };
}
export const formatFullDateTime = (value) =>
  value ? new Date(value).toLocaleString("zh-CN") : "-";
export const formatExtensionCardTitle = (value) => {
  const text = String(value || "").trim();
  if (!text) return "";

  return text
    .replace(/[-_]+/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => {
      if (/^[A-Z0-9]{2,3}$/.test(word)) return word;
      return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
    })
    .join(" ");
};

export function getShareConfigLabel(shareConfig) {
  const config = shareConfig || {};
  const readScope = config.version === 2 ? config.read_scope : config;
  const manageScope = config.manage_scope;
  if (config.version === 2 && !config.read_scope && !manageScope) return "仅所有者";
  const scopeLabel = (scope) => {
    if (!scope) return "无";
    if (scope.access_level === "global") return "全局";
    if (scope.access_level === "department") return `部门(${scope.department_ids?.length || 0})`;
    return `用户(${scope.user_uids?.length || 0})`;
  };
  return manageScope
    ? `读${scopeLabel(readScope)} · 管${scopeLabel(manageScope)}`
    : `只读${scopeLabel(readScope)}`;
}
