import "server-only";
import { createClient } from "@/lib/supabase/server";

/** Server-side call to the FastAPI backend with the user's access token. Never used from the browser. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const supabase = await createClient();
  const { data: user } = await supabase.auth.getUser(); // validates the session with Supabase
  const { data } = await supabase.auth.getSession();
  if (!user.user || !data.session) throw new Error("UNAUTHENTICATED");
  const headers = new Headers(init.headers);
  headers.set("authorization", `Bearer ${data.session.access_token}`);
  headers.set("origin", process.env.APP_ORIGIN ?? "http://localhost:3000");
  if (init.method && init.method !== "GET") headers.set("idempotency-key", crypto.randomUUID());
  return fetch(`${process.env.API_BASE_URL ?? "http://127.0.0.1:8000"}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
}
