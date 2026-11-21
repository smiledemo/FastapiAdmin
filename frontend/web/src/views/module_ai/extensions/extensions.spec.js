import { describe, it, expect, vi, beforeEach } from "vitest";
import { shallowMount, flushPromises } from "@vue/test-utils";
const { request, api } = vi.hoisted(() => ({
  request: vi.fn(),
  api: {
    prepareRemoteSkills: vi.fn(),
    discardSkillInstallDraft: vi.fn(),
    confirmPersonalSkillInstallDraft: vi.fn(),
    confirmSkillInstallDraft: vi.fn(),
  },
}));
vi.mock("@utils", () => ({ request }));
vi.mock("@/api/module_system/user", () => ({
  UserAPI: { listUser: vi.fn(async () => ({ data: { data: { items: [] } } })) },
}));
vi.mock("@/api/module_system/dept", () => ({
  default: { listDept: vi.fn(async () => ({ data: { data: [] } })) },
}));
vi.mock("./components/support", () => ({
  useUserStore: () => ({ isAdmin: true, uid: "17", departmentId: 3 }),
}));
vi.mock("@/api/module_ai/extensions/skill_api", () => ({ skillApi: api }));
import ShareConfigForm from "./components/ShareConfigForm.vue";
import SkillInstallFlowModal from "./components/SkillInstallFlowModal.vue";
import { mcpApi } from "@/api/module_ai/extensions/mcp_api";
import { apiGet, apiPost } from "@/api/module_ai/extensions/base";
const state = (w) => w.vm.$.setupState;
beforeEach(() => vi.clearAllMocks());
describe("扩展接口适配", () => {
  it("编码 MCP 标识并保留顶层业务字段", async () => {
    request.mockResolvedValue({ data: { code: 0, success: true, enabled: false } });
    expect((await mcpApi.toggleMcpServerTool("server/a", "tool/b")).enabled).toBe(false);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/agents/system/mcp-servers/server%2Fa/tools/tool%2Fb/toggle",
        method: "put",
      })
    );
  });
  it("上传文件使用 multipart 边界，不继承 JSON Content-Type", async () => {
    const form = new FormData();
    form.append("file", new Blob(["skill"]), "SKILL.md");
    request.mockResolvedValue({ data: { success: true } });
    await apiPost("/api/skills/import/prepare", form);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({ data: form, headers: { "Content-Type": undefined } })
    );
  });
  it("保留导出二进制内容", async () => {
    const blob = new Blob(["zip"]);
    request.mockResolvedValue({ data: blob });
    expect(await (await apiGet("/api/system/skills/demo/export", {}, true, "blob")).blob()).toBe(
      blob
    );
  });
});
describe("共享范围", () => {
  it("拒绝超出读取范围的管理权限", async () => {
    const w = shallowMount(ShareConfigForm, {
      props: {
        modelValue: {
          version: 2,
          read_scope: { access_level: "user", user_uids: ["17"], department_ids: [] },
          manage_scope: { access_level: "global", user_uids: [], department_ids: [] },
        },
      },
    });
    await flushPromises();
    expect(w.vm.validate()).toEqual({ valid: false, message: "管理权限必须包含在读取权限范围内" });
    w.unmount();
  });
  it("指定人不能为空；可自动选择当前系统用户主键", async () => {
    const config = {
      version: 2,
      read_scope: { access_level: "user", user_uids: [], department_ids: [] },
      manage_scope: null,
    };
    const w = shallowMount(ShareConfigForm, { props: { modelValue: config } });
    await flushPromises();
    expect(w.vm.validate().valid).toBe(false);
    await w.setProps({ autoSelectUserDept: true, modelValue: { ...config } });
    await flushPromises();
    expect(w.vm.scopes.read_scope.user_uids).toEqual(["17"]);
    expect(w.vm.validate().valid).toBe(true);
    w.unmount();
  });
});
describe("安装草稿", () => {
  const draft = {
    draft_id: "draft-1",
    source: "owner/repo",
    source_type: "remote",
    items: [{ slug: "demo", success: true }],
    allowed_access_levels: ["user"],
  };
  it("等待确认才安装到个人空间，并保留失败结果", async () => {
    api.prepareRemoteSkills.mockResolvedValue({ data: draft });
    api.confirmPersonalSkillInstallDraft.mockResolvedValue({
      data: [{ requested_slug: "demo", success: false, error: "下载失败" }],
    });
    api.discardSkillInstallDraft.mockResolvedValue({ success: true });
    const w = shallowMount(SkillInstallFlowModal, {
      props: {
        open: true,
        flow: { kind: "remote", requests: [{ source: "owner/repo", skills: ["demo"] }] },
      },
    });
    await flushPromises();
    expect(state(w).phase).toBe("reviewing");
    expect(api.confirmPersonalSkillInstallDraft).not.toHaveBeenCalled();
    await state(w).installDrafts();
    expect(api.confirmPersonalSkillInstallDraft).toHaveBeenCalledWith("draft-1", ["demo"]);
    expect(api.confirmSkillInstallDraft).not.toHaveBeenCalled();
    expect(state(w).failedInstallItems[0].error).toBe("下载失败");
    expect(state(w).phase).toBe("result");
    w.unmount();
  });
  it("取消确认清理草稿且不提交安装", async () => {
    const w = shallowMount(SkillInstallFlowModal, {
      props: { open: true, flow: { kind: "draft", drafts: [draft] } },
    });
    await flushPromises();
    await state(w).handleClose();
    expect(api.discardSkillInstallDraft).toHaveBeenCalledWith("draft-1");
    expect(api.confirmPersonalSkillInstallDraft).not.toHaveBeenCalled();
    expect(w.emitted("close")).toHaveLength(1);
    w.unmount();
  });
});
