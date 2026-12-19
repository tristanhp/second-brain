// Every call to the app's own API. The browser sends the session cookie and, on writes, the
// Origin header the server checks.

export interface Note {
  id: string;
  title: string | null;
  ai_title: string | null;
  content: string;
  tags: string[];
  kind: string;
  source_url: string | null;
  version: number;
  created_at: string;
}
export type NoteRef = Pick<Note, "id" | "title" | "ai_title" | "kind" | "created_at">;
export interface Version extends Pick<Note, "version" | "title" | "content" | "created_at"> {
  author: string;
}
export interface Citation {
  quote: string;
  note: NoteRef;
}
export interface AskResult {
  outcome: "answered" | "partial" | "not_found" | "list";
  reason: "no_match" | "not_answerable" | "unverified" | null;
  statements: { text: string; citations: Citation[] }[];
  notes: Note[];
  total: number | null;
  plan: { date_from: string | null; date_to: string | null };
}
export interface Token {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
}
export interface Grant {
  id: string;
  client_name: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly body?: { current?: Note },
  ) {
    super(message);
  }
}

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));

let onUnauthorized = () => {};
export const whenLoggedOut = (handler: () => void) => (onUnauthorized = handler);

async function send(path: string, options: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, options);
  } catch (cause) {
    if ((cause as Error).name === "AbortError") throw cause;
    throw new ApiError(0, "Can't reach Second Brain. Check your connection.");
  }
  if (response.ok) return response;
  const body = await response.json().catch(() => null);
  const detail = Array.isArray(body?.detail) ? body.detail[0]?.msg : body?.detail;
  if (response.status === 401 && path !== "/auth/login") onUnauthorized();
  throw new ApiError(response.status, detail ?? `Request failed (${response.status})`, body);
}

interface Options {
  method?: string;
  json?: unknown;
  form?: FormData;
  signal?: AbortSignal;
}

export async function api<T = void>(path: string, { method = "GET", json, form, signal }: Options = {}): Promise<T> {
  const headers = json ? { "Content-Type": "application/json" } : undefined;
  const body = json ? JSON.stringify(json) : form;
  const response = await send(path, { method, headers, body, signal });
  return (response.status === 204 ? undefined : await response.json()) as T;
}

/** `POST /ask` as server-sent events: progress, then one result. */
export async function ask(question: string, onProgress: (step: string) => void, signal: AbortSignal): Promise<AskResult> {
  const response = await send("/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ question, analyze: true }),
    signal,
  });
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = block.match(/^event: (.*)$/m)?.[1];
      const data = JSON.parse(block.match(/^data: (.*)$/m)?.[1] ?? "null");
      if (event === "progress") onProgress(data.step);
      if (event === "result") return data as AskResult;
      if (event === "error") throw new ApiError(503, data.detail);
    }
  }
  throw new ApiError(0, "The connection dropped before the answer arrived.");
}
