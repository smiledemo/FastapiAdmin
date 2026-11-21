import { beforeEach, describe, expect, it, vi } from "vitest";
import { shallowMount } from "@vue/test-utils";

const { permissions, route } = vi.hoisted(() => ({
  permissions: new Set(),
  route: { path: "/ai/extensions", query: {} },
}));
vi.mock("@/hooks/core/useAuth", () => ({
  useAuth: () => ({ hasAuth: (permission) => permissions.has(permission) }),
}));
vi.mock("vue-router", () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  onBeforeRouteUpdate: vi.fn(),
}));
vi.mock("./components/SkillCardList.vue", () => ({
  default: { name: "SkillCardList", template: "<div/>" },
}));
vi.mock("./components/ToolsCardList.vue", () => ({
  default: { name: "ToolsCardList", template: "<div/>" },
}));
vi.mock("./components/McpCardList.vue", () => ({
  default: { name: "McpCardList", template: "<div/>" },
}));
vi.mock("../agent_manage/AgentManagePanel.vue", () => ({
  default: { name: "AgentManagePanel", template: "<div/>" },
}));
vi.mock("../agent_manage/ScheduledAgentsView.vue", () => ({
  default: { name: "ScheduledAgentsView", template: "<div/>" },
}));
import Extensions from "./index.vue";
import Management from "../agent_manage/index.vue";
import Schedules from "../scheduled_agents/index.vue";

const mount = (component) =>
  shallowMount(component, {
    global: {
      stubs: {
        ElTabs: { template: "<div><slot /></div>" },
        ElTabPane: { props: ["label"], template: "<span>{{ label }}</span>" },
      },
    },
  });
beforeEach(() => {
  permissions.clear();
  permissions.add("module_ai:extensions:query");
  route.path = "/ai/extensions";
  route.query = {};
});
describe("智能体菜单权限", () => {
  it("只有标签权限、没有扩展菜单权限时不挂载页面", () => {
    permissions.delete("module_ai:extensions:query");
    permissions.add("module_ai:skills:query");
    const wrapper = mount(Extensions);
    expect(wrapper.findComponent({ name: "SkillCardList" }).exists()).toBe(false);
  });
  it("没有菜单授权时不显示技能，指定标签不能绕过授权", () => {
    route.query.tab = "mcp";
    const wrapper = mount(Extensions);
    expect(wrapper.findComponent({ name: "SkillCardList" }).exists()).toBe(false);
    expect(wrapper.text()).not.toContain("技能");
    expect(wrapper.text()).not.toContain("MCP");
    expect(wrapper.text()).not.toContain("工具");
  });
  it("获得技能菜单授权后才挂载技能列表", () => {
    permissions.add("module_ai:skills:query");
    const wrapper = mount(Extensions);
    expect(wrapper.findComponent({ name: "SkillCardList" }).exists()).toBe(true);
    expect(wrapper.text()).toContain("技能");
  });
  it("只有工具权限时默认进入工具且不显示技能", () => {
    permissions.add("module_ai:tools:query");
    const wrapper = mount(Extensions);
    expect(wrapper.findComponent({ name: "ToolsCardList" }).exists()).toBe(true);
    expect(wrapper.findComponent({ name: "SkillCardList" }).exists()).toBe(false);
  });
  it("工具和 MCP 独立授权", () => {
    permissions.add("module_ai:tools:query");
    route.query.tab = "tools";
    const wrapper = mount(Extensions);
    expect(wrapper.findComponent({ name: "ToolsCardList" }).exists()).toBe(true);
    expect(wrapper.text()).toContain("工具");
    expect(wrapper.text()).not.toContain("MCP");
  });
  it("同时拥有两项权限时两个页面也不显示切换标签", () => {
    permissions.add("module_ai:agents:query");
    permissions.add("module_ai:scheduled_agents:query");
    const agents = mount(Management);
    const schedules = mount(Schedules);
    expect(agents.findComponent({ name: "ScheduledAgentsView" }).exists()).toBe(false);
    expect(schedules.findComponent({ name: "AgentManagePanel" }).exists()).toBe(false);
    expect(agents.find("el-tabs").exists()).toBe(false);
    expect(schedules.find("el-tabs").exists()).toBe(false);
  });
  it("仅有任务权限时不挂载智能体管理页面", () => {
    permissions.add("module_ai:scheduled_agents:query");
    route.path = "/ai/scheduled-agents";
    const wrapper = mount(Schedules);
    expect(wrapper.findComponent({ name: "ScheduledAgentsView" }).exists()).toBe(true);
    expect(wrapper.findComponent({ name: "AgentManagePanel" }).exists()).toBe(false);
  });
  it("仅有智能体权限时不显示任务标签", () => {
    permissions.add("module_ai:agents:query");
    route.path = "/ai/agents";
    const wrapper = mount(Management);
    expect(wrapper.findComponent({ name: "AgentManagePanel" }).exists()).toBe(true);
    expect(wrapper.text()).not.toContain("定时任务");
    expect(wrapper.find("el-tabs").exists()).toBe(false);
  });
});
