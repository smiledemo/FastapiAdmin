// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
vi.mock("@utils", () => ({ request: vi.fn() }));
import { request } from "@utils";
import { scheduledAgentApi } from "./api";

describe("schedule transport preserves the reference retry contract", () => {
  it("carries definitive HTTP failures into autosave status", async () => {
    const error = Object.assign(new Error("invalid schedule"), {
      code: 422,
      data: { msg: "invalid schedule" },
    });
    request.mockRejectedValueOnce(error);
    await expect(
      scheduledAgentApi.create({ request_id: "create-request-1" })
    ).rejects.toMatchObject({ status: 422 });
  });
  it("leaves a network failure unknown so creation can replay the same ID", async () => {
    const error = Object.assign(new Error("network"), { code: 400 });
    request.mockRejectedValueOnce(error);
    await expect(
      scheduledAgentApi.create({ request_id: "create-request-1" })
    ).rejects.not.toHaveProperty("status");
  });
  it("passes the stable run-now ID without rewriting it", async () => {
    request.mockResolvedValueOnce({ data: { status: "pending" } });
    await expect(scheduledAgentApi.runNow("job/1", "stable-request-1")).resolves.toEqual({
      status: "pending",
    });
    expect(request).toHaveBeenLastCalledWith(
      expect.objectContaining({
        url: "/agents/scheduled-tasks/job%2F1/run-now",
        data: { request_id: "stable-request-1" },
      })
    );
  });
});

it("unwraps the actual backend response envelope", async () => {
  request.mockResolvedValueOnce({
    data: { code: 0, msg: "操作成功", data: { jobs: [{ id: "job-1" }] } },
  });
  await expect(scheduledAgentApi.list()).resolves.toEqual({ jobs: [{ id: "job-1" }] });
});
