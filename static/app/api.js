// Calls to the backend. Every failure becomes an ApiError with a readable message.

export class ApiError extends Error {
  constructor(status, body) {
    super(body.message || "The request failed.");
    this.status = status;
    this.code = body.code;
    this.details = body.details;
  }
}

const memory = { actor: "" };

export function getActor() {
  try { return localStorage.getItem("actor") || ""; } catch { return memory.actor; }
}

export function setActor(name) {
  memory.actor = name;
  try { localStorage.setItem("actor", name); } catch { /* storage is blocked */ }
}

async function call(method, path, body) {
  const headers = {};
  if (getActor()) headers["x-actor"] = encodeURIComponent(getActor());
  if (body && !(body instanceof FormData)) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(`/api/v1${path}`, { method, headers, body });
  } catch {
    throw new ApiError(0, { message: "InvoiceFlow is not responding. Is the server running?" });
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data);
  return data;
}

export const get = (path) => call("GET", path);
export const post = (path, body) => call("POST", path, body);
export const patch = (path, body) => call("PATCH", path, body);
export function upload(file) {
  const form = new FormData();
  form.append("file", file);
  return call("POST", "/invoices/upload", form);
}
