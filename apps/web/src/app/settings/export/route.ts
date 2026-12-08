import { call } from "@/lib/call";

export async function GET() {
  const r = await call<unknown>("/api/v1/profile/export");
  if (!r.ok) return new Response(r.message, { status: 502 });
  return new Response(JSON.stringify(r.data, null, 2), {
    headers: { "content-type": "application/json", "content-disposition": 'attachment; filename="vbinge-export.json"' },
  });
}
