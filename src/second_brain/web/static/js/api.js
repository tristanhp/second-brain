// Every call to the app's own API. The browser sends the session cookie and, on writes, the
// Origin header the server checks.

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

let onUnauthorized = () => {};
export const whenLoggedOut = (handler) => (onUnauthorized = handler);

async function send(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (cause) {
    if (cause.name === "AbortError") throw cause;
    throw new ApiError(0, "Can't reach Second Brain. Check your connection.");
  }
  if (response.ok) return response;
  const body = await response.json().catch(() => null);
  const detail = Array.isArray(body?.detail) ? body.detail[0]?.msg : body?.detail;
  if (response.status === 401 && path !== "/auth/login") onUnauthorized();
  throw new ApiError(response.status, detail ?? `Request failed (${response.status})`, body);
}

export async function api(path, { method = "GET", json, form, signal } = {}) {
  const headers = json ? { "Content-Type": "application/json" } : undefined;
  const body = json ? JSON.stringify(json) : form;
  const response = await send(path, { method, headers, body, signal });
  return response.status === 204 ? null : response.json();
}

/** `POST /ask` as server-sent events: progress, then one result. */
export async function ask(question, { onProgress, signal }) {
  const response = await send("/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ question, analyze: true }),
    signal,
  });
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = block.match(/^event: (.*)$/m)?.[1];
      const data = JSON.parse(block.match(/^data: (.*)$/m)?.[1] ?? "null");
      if (event === "progress") onProgress(data.step);
      if (event === "result") return data;
      if (event === "error") throw new ApiError(503, data.detail);
    }
  }
  throw new ApiError(0, "The connection dropped before the answer arrived.");
}
