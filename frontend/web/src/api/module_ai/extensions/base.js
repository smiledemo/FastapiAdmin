import { request } from "@utils";

const call = async (url, method, data, responseType) => {
  const response = await request({
    url: `/agents${url.replace(/^\/api/, "")}`,
    method,
    ...(method === "get" ? { params: data } : { data }),
    ...(data instanceof FormData ? { headers: { "Content-Type": undefined } } : {}),
    timeout: 0,
    responseType,
    showSuccessMessage: false,
  });
  return responseType === "blob" ? { blob: async () => response.data } : response.data;
};
export const apiGet = (url, params = {}, _auth = true, responseType) => {
  void _auth;
  return call(url, "get", params, responseType);
};
export const apiPost = (url, data) => call(url, "post", data);
export const apiPut = (url, data) => call(url, "put", data);
export const apiDelete = (url) => call(url, "delete");
export const apiAdminGet = apiGet;
export const apiAdminPost = apiPost;
export const apiAdminPut = apiPut;
export const apiAdminDelete = apiDelete;
