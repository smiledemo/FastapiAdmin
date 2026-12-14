import { ElMessageBox } from "element-plus";

export type ReviewEvent = {
  id: number;
  revision: number;
  action: string;
  actor_id: number;
  reason: string;
  created_at: string;
};
export type ItemState = "draft" | "department_review" | "department_approved";
export type RoundState = "preparation" | "hospital_review" | "reviewed";
export type IssueState = "assigned" | "in_progress" | "pending_review" | "closed";
export const itemStates: Record<ItemState, string> = {
  draft: "填报中",
  department_review: "待科室审核",
  department_approved: "科室审核通过",
};
export const roundStates: Record<RoundState, string> = {
  preparation: "填报与科室审核",
  hospital_review: "待院级复核",
  reviewed: "院级复核通过",
};
export const issueStates: Record<IssueState, string> = {
  assigned: "待整改",
  in_progress: "整改中",
  pending_review: "待复核",
  closed: "已关闭",
};
export const issueLabels: Record<string, string> = {
  dispatch: "派发",
  start: "开始整改",
  submit: "提交整改复核",
  return: "退回整改",
  close: "复核关闭",
  withdraw: "撤回本次举证",
  reassign: "调整整改分工",
};
export const itemActions: Record<string, string> = {
  submit: "提交科室审核",
  department_approve: "科室审核通过",
  department_return: "科室退回修改",
};
export const roundActions: Record<string, string> = {
  create: "新建轮次",
  submit: "提交院级复核",
  approve: "院级复核通过",
  return: "退回本轮",
  recall: "撤回本次提交",
};

export async function actionReason(title: string, prompt = "填写办理说明及依据", maxLength = 500) {
  const result = await ElMessageBox.prompt(prompt, title, {
    inputType: "textarea",
    inputValidator: (value) =>
      (!!value?.trim() && value.trim().length <= maxLength) || `请输入 1 至 ${maxLength} 字`,
  }).catch(() => null);
  return result?.value.trim();
}
