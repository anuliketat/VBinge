import { Suspense } from "react";
import { call } from "@/lib/call";
import type { TitleCard } from "@/lib/types";
import { TitleList } from "@/components/TitleList";

async function List() {
  const r = await call<{ results: TitleCard[] }>("/api/v1/watchlist");
  if (!r.ok) return <p role="alert" className="mt-4">{r.message}</p>;
  if (r.data.results.length === 0) return <p className="mt-4">Nothing saved yet. Save a title from its page.</p>;
  return <TitleList titles={r.data.results} />;
}

export default function WatchlistPage() {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Watchlist</h1>
      <Suspense fallback={<p className="mt-4 text-sm">Loading…</p>}>
        <List />
      </Suspense>
    </main>
  );
}
