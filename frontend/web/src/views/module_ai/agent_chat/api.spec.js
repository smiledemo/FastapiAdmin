import { beforeEach, describe, expect, it, vi } from "vitest";
const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@utils", () => ({ request }));
vi.mock("@utils/auth", () => ({ Auth: { getAccessToken: () => "token" } }));
import { chatWorkspaceApi } from "./api";
beforeEach(() => vi.clearAllMocks());
describe("对话工作台接口协议", () => {
  it("读取真实后台响应中的业务数据", async () => {
    request.mockResolvedValue({
      data: { code: 0, msg: "操作成功", data: { projects: [{ id: "p" }] } },
    });
    expect((await chatWorkspaceApi.projects()).projects).toEqual([{ id: "p" }]);
  });
  it("将确定的 HTTP 拒绝与网络未知结果区分", async () => {
    request.mockRejectedValueOnce({ status: 409, data: { msg: "请先审批" } });
    await expect(chatWorkspaceApi.send({})).rejects.toMatchObject({
      status: 409,
      message: "请先审批",
    });
    request.mockRejectedValueOnce(Object.assign(new Error("network"), { code: 400 }));
    await expect(chatWorkspaceApi.send({})).rejects.not.toHaveProperty("status");
  });
});
