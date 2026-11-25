// Calls to the owner's own app API (served by their representative). Every change carries the session's
// CSRF token; a 401 sends the person back to sign in.
let csrf = "";
export const setCsrf = (token) => { csrf = token; };

export class ApiError extends Error {
  constructor(status, detail, body) {
    super(typeof detail === "string" ? detail : "Request failed");
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    headers: { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...(method !== "GET" ? { "X-CSRF-Token": csrf } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  const data = response.headers.get("content-type")?.includes("json") ? await response.json() : null;
  if (response.status === 401 && path !== "/api/session") {
    window.dispatchEvent(new Event("signed-out"));
  }
  if (!response.ok) throw new ApiError(response.status, data?.detail ?? response.statusText, data);
  return data;
}

// Errors from a request check, as {field: message}.
export function fieldErrors(error) {
  const list = error?.detail?.errors ?? [];
  return Object.fromEntries(list.map((e) => {
    const [field, ...rest] = e.split(": ");
    return [field, rest.join(": ")];
  }));
}
