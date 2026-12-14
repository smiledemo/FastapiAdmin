import { ref, shallowRef } from "vue";
import { api, newKey } from "../archive/intake";

export function ledger<T>() {
  const items = shallowRef<T[]>([]);
  const offset = ref(0);
  const more = ref(false);
  async function load(path: string, start = 0, params: Record<string, string> = {}) {
    const page = await api<{ items: T[]; has_more: boolean }>(path, {
      params: { ...params, offset: start },
    });
    items.value = page.items;
    offset.value = start;
    more.value = page.has_more;
  }
  return { items, offset, more, load };
}

export function operations() {
  const busy = ref(false);
  const error = ref("");
  const message = ref("");
  const keys = new Map<string, string>();
  async function perform(action: () => Promise<void>) {
    if (busy.value) return;
    busy.value = true;
    error.value = message.value = "";
    try {
      await action();
    } catch (e) {
      error.value =
        e instanceof FormIssue
          ? e.message
          : message.value
            ? "操作已返回，列表刷新失败，请刷新核实。"
            : "操作未确认，请核对权限、配置与参数。提交超时请保留原条件重试。";
    } finally {
      busy.value = false;
    }
  }
  async function submit<T>(path: string, body: object) {
    const signature = JSON.stringify([path, body]);
    const key = keys.get(signature) ?? newKey();
    keys.set(signature, key);
    const result = await api<T>(path, {
      method: "post",
      data: { ...body, request_key: key },
      timeout: 90000,
    });
    keys.delete(signature);
    return result;
  }
  return { busy, error, message, perform, submit };
}
export class FormIssue extends Error {}
