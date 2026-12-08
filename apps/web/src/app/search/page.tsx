import { Suspense } from "react";
import { call } from "@/lib/call";
import type { SearchOut } from "@/lib/types";
import { TitleList } from "@/components/TitleList";

async function Results({ q }: { q: Promise<string | undefined> }) {
  const query = (await q)?.trim();
  if (!query || query.length < 2) return <p className="mt-4 text-sm">Type at least two letters to search.</p>;
  const r = await call<SearchOut>(`/api/v1/titles?query=${encodeURIComponent(query)}`);
  if (!r.ok) return <p role="alert" className="mt-4">{r.message}</p>;
  return (
    <>
      {r.data.ingest_queued && (
        <p role="status" className="mt-4 text-sm">
          Few matches so far. A background lookup was queued; search again in a minute for more.
        </p>
      )}
      {r.data.results.length === 0 ? <p className="mt-4">No titles found yet.</p> : <TitleList titles={r.data.results} />}
    </>
  );
}

export default function SearchPage({ searchParams }: PageProps<"/search">) {
  const q = searchParams.then((s) => (typeof s.q === "string" ? s.q : undefined));
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Search</h1>
      <form action="/search" className="mt-4 flex gap-2" role="search">
        <label htmlFor="q" className="sr-only">Title</label>
        <input id="q" name="q" type="search" required minLength={2} placeholder="Search titles"
          className="flex-1 rounded border border-neutral-400 bg-transparent px-3 py-2" />
        <button type="submit" className="rounded bg-neutral-900 px-3 py-2 text-white dark:bg-neutral-100 dark:text-neutral-900">
          Search
        </button>
      </form>
      <Suspense fallback={<p className="mt-4 text-sm">Searching…</p>}>
        <Results q={q} />
      </Suspense>
    </main>
  );
}
