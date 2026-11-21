import { beforeEach, describe, expect, it, vi } from "vitest";

const { store } = vi.hoisted(() => ({
  store: { basicInfo: { is_superuser: false, roles: [{ code: "ADMIN" }] }, prems: [] as string[] },
}));
vi.mock("@stores", () => ({ useUserStore: () => store }));
vi.mock("pinia", () => ({ storeToRefs: () => ({ info: { value: {} } }) }));
vi.mock("vue-router", () => ({ useRoute: () => ({ meta: {} }) }));
vi.mock("@/hooks/core/useAppMode", () => ({
  useAppMode: () => ({ isFrontendMode: { value: false } }),
}));
vi.mock("@/constants", () => ({ ROLE_ROOT: "ADMIN" }));
import { useAuth } from "./useAuth";

beforeEach(() => {
  store.prems = [];
  store.basicInfo.is_superuser = false;
});
describe("菜单权限检查", () => {
  it("管理员角色不能绕过菜单授权", () => {
    expect(useAuth({ menuOnly: true }).hasAuth("module_ai:mcp:query")).toBe(false);
  });
  it("保留其他页面原有角色检查行为", () => {
    expect(useAuth().hasAuth("module_ai:mcp:query")).toBe(true);
  });
  it("按具体菜单权限授予访问", () => {
    store.prems = ["module_ai:tools:query"];
    const { hasAuth } = useAuth({ menuOnly: true });
    expect(hasAuth("module_ai:tools:query")).toBe(true);
    expect(hasAuth("module_ai:mcp:query")).toBe(false);
  });
  it("系统超级管理员仍可访问", () => {
    store.basicInfo.is_superuser = true;
    expect(useAuth({ menuOnly: true }).hasAuth("module_ai:mcp:query")).toBe(true);
  });
});
