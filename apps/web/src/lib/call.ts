import "server-only";
import { apiFetch } from "@/lib/api";

export type ApiResult<T> = { ok: true; data: T } | { ok: false; message: string };

/** GET/mutate against the API and turn any failure into a short message for the page. */
export async function call<T>(path: string, init: RequestInit = {}): Promise<ApiResult<T>> {
  try {
    const res = await apiFetch(path, init);
    if (res.ok) return { ok: true, data: (await res.json()) as T };
    if (res.status === 403) return { ok: false, message: "This account is not on the allowlist." };
    const body = await res.json().catch(() => null);
    return { ok: false, message: body?.error?.message ?? `The API returned an error (${res.status}).` };
  } catch {
    return { ok: false, message: "Could not reach the API. Start it with `make dev`." };
  }
}

export const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "content-type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});
