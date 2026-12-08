import Link from "next/link";
import { Suspense } from "react";
import { call } from "@/lib/call";
import type { ProfileOut } from "@/lib/types";

type M = { label: string; importance: number; state: string; features: { feature_key: string; direction: string; strength: number }[] };

function Motifs({ motifs }: { motifs: M[] }) {
  return (
    <ul className="flex flex-col gap-2 text-sm">
      {motifs.map((m) => (
        <li key={m.label} className="rounded border border-neutral-300 p-2 dark:border-neutral-700">
          <strong>{m.label}</strong> · importance {Math.round(m.importance * 100)}%
          <br />
          {m.features.map((f) => `${f.direction.toLowerCase()} ${f.feature_key}`).join(" · ")}
        </li>
      ))}
    </ul>
  );
}

async function View() {
  const r = await call<ProfileOut>("/api/v1/profile");
  if (!r.ok) return <p role="alert">{r.message}</p>;
  const p = r.data;
  const confirmed = p.confirmed_motifs as unknown as M[];
  const uncertainMotifs = (p.uncertain as unknown as (M & { statement?: string; confidence?: number })[]).filter((u) => !u.statement);
  const guesses = (p.uncertain as unknown as { statement?: string; confidence?: number }[]).filter((u) => u.statement);
  return (
    <>
      <p className="text-sm">Profile version {p.profile_version}. Earlier versions are never changed.</p>
      <section aria-labelledby="confirmed" className="mt-4">
        <h2 id="confirmed" className="font-medium">Confirmed by you</h2>
        {confirmed.length === 0 ? <p className="text-sm">Nothing confirmed yet. <Link href="/taste" className="underline">Start the interview</Link>.</p> : <Motifs motifs={confirmed} />}
      </section>
      <section aria-labelledby="uncertain" className="mt-6">
        <h2 id="uncertain" className="font-medium">Uncertain — not used until you confirm</h2>
        {uncertainMotifs.length > 0 && <Motifs motifs={uncertainMotifs} />}
        {guesses.length === 0 && uncertainMotifs.length === 0 && p.pending_proposals.length === 0 && <p className="text-sm">None.</p>}
        <ul className="text-sm">{guesses.map((g) => <li key={g.statement}>Guess: {g.statement} ({Math.round((g.confidence ?? 0) * 100)}% sure)</li>)}</ul>
        {p.pending_proposals.length > 0 && (
          <p className="mt-2 text-sm">{p.pending_proposals.length} proposal(s) waiting. <Link href="/taste" className="underline">Review them</Link>.</p>
        )}
      </section>
      <section aria-labelledby="constraints" className="mt-6">
        <h2 id="constraints" className="font-medium">Rules you set</h2>
        {p.constraints.length === 0 ? <p className="text-sm">None. Set them in <Link href="/settings" className="underline">Settings</Link>.</p> : (
          <ul className="text-sm">{p.constraints.map((c) => <li key={String(c.id)}>{String(c.kind)}: {JSON.stringify(c.rule)}</li>)}</ul>
        )}
      </section>
    </>
  );
}

export default function ProfilePage() {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Taste profile</h1>
      <Suspense fallback={<p className="mt-4 text-sm">Loading…</p>}>
        <View />
      </Suspense>
    </main>
  );
}
