import { Suspense } from "react";
import { call } from "@/lib/call";
import { runJob } from "./actions";

type Status = {
  jobs: { queue: string; state: string; n: number }[];
  dead_letters: { job_id: string; job_type: string; error_code: string; created_at: string; replayed_at: string | null }[];
  api_usage: { source_key: string; usage_date: string; requests: number; errors: number; rate_limited: number }[];
  sources: { key: string; enabled: boolean; reviewed: boolean }[];
  storage: { db_mb: number; warn_mb: number; stop_mb: number; ingestion_paused: boolean };
  catalog: { titles: number; open_spans: number };
};
const JOBS = ["provider_registry_sync", "catalog_delta_sync", "availability_refresh", "availability_reconcile", "storage_budget_check"];

async function Panel() {
  const r = await call<Status>("/api/v1/admin/status");
  if (!r.ok) return <p role="alert">{r.message}</p>;
  const s = r.data;
  return (
    <div className="flex flex-col gap-6 text-sm">
      <section aria-labelledby="storage">
        <h2 id="storage" className="font-medium">Storage and catalogue</h2>
        <p>
          Database {s.storage.db_mb} MB (warn {s.storage.warn_mb}, stop {s.storage.stop_mb}). Ingestion{" "}
          {s.storage.ingestion_paused ? "PAUSED" : "running"}. {s.catalog.titles} titles, {s.catalog.open_spans} open
          availability spans.
        </p>
      </section>
      <section aria-labelledby="sources">
        <h2 id="sources" className="font-medium">Sources</h2>
        <ul>{s.sources.map((x) => (
          <li key={x.key}>{x.key}: {x.enabled ? "enabled" : "disabled"}{x.reviewed ? ", reviewed" : ", not reviewed"}</li>
        ))}</ul>
      </section>
      <section aria-labelledby="jobs">
        <h2 id="jobs" className="font-medium">Jobs</h2>
        {s.jobs.length === 0 ? <p>No jobs yet.</p> : (
          <table><caption className="sr-only">Job counts</caption>
            <thead><tr><th scope="col" className="pr-4 text-left">Queue</th><th scope="col" className="pr-4 text-left">State</th><th scope="col" className="text-left">Count</th></tr></thead>
            <tbody>{s.jobs.map((j) => <tr key={j.queue + j.state}><td className="pr-4">{j.queue}</td><td className="pr-4">{j.state}</td><td>{j.n}</td></tr>)}</tbody>
          </table>
        )}
        <form action={runJob} className="mt-3 flex gap-2">
          <label htmlFor="job_type" className="sr-only">Job type</label>
          <select id="job_type" name="job_type" className="rounded border border-neutral-400 bg-transparent px-2 py-1">
            {JOBS.map((j) => <option key={j} value={j}>{j}</option>)}
          </select>
          <button type="submit" className="rounded border border-neutral-400 px-3 py-1">Run now</button>
        </form>
      </section>
      <section aria-labelledby="dlq">
        <h2 id="dlq" className="font-medium">Dead letters (replay with `make dlq ARGS=--replay`)</h2>
        {s.dead_letters.length === 0 ? <p>None.</p> : (
          <ul>{s.dead_letters.map((d) => (
            <li key={d.job_id}>{d.job_type} · {d.error_code} · {d.created_at}{d.replayed_at ? " · replayed" : ""}</li>
          ))}</ul>
        )}
      </section>
      <section aria-labelledby="usage">
        <h2 id="usage" className="font-medium">API usage (last 14 days)</h2>
        {s.api_usage.length === 0 ? <p>No calls recorded yet.</p> : (
          <ul>{s.api_usage.map((u) => (
            <li key={u.source_key + u.usage_date}>{u.usage_date} · {u.source_key}: {u.requests} requests, {u.errors} errors, {u.rate_limited} rate limited</li>
          ))}</ul>
        )}
      </section>
    </div>
  );
}

export default function AdminPage() {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="mb-4 text-2xl font-semibold">Admin</h1>
      <Suspense fallback={<p className="text-sm">Loading…</p>}>
        <Panel />
      </Suspense>
    </main>
  );
}
