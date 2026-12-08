import Link from "next/link";
import { Suspense } from "react";
import { call } from "@/lib/call";
import type { Availability, TitleOut } from "@/lib/types";
import { AvailabilityBadge } from "@/components/AvailabilityBadge";
import { sendFeedback } from "./actions";

const ACTIONS: [string, string][] = [
  ["SAVED", "Save for later"],
  ["STARTED", "Started"],
  ["COMPLETED", "Finished"],
  ["LIKED", "Liked"],
  ["LOVED", "Loved (anchor)"],
  ["DISLIKED", "Disliked"],
  ["NOT_FOR_ME", "Not for me (anchor)"],
  ["HIDDEN", "Hide"],
];

async function Detail({ id }: { id: Promise<string> }) {
  const titleId = await id;
  const r = await call<TitleOut>(`/api/v1/titles/${titleId}`);
  if (!r.ok) return <p role="alert">{r.message}</p>;
  const t = r.data;
  const av = t.availability as unknown as Availability;
  const act = sendFeedback.bind(null, t.id);
  return (
    <>
      <h1 className="text-2xl font-semibold">{t.title}</h1>
      <p className="text-sm text-neutral-600 dark:text-neutral-400">
        {t.media_type === "SERIES" ? "Series" : "Movie"}{t.year ? ` · ${t.year}` : ""}
        {t.original_language ? ` · ${t.original_language}` : ""}
        {t.watch_state ? ` · your status: ${t.watch_state.replace("_", " ").toLowerCase()}` : ""}
      </p>
      <section aria-labelledby="avail" className="mt-4">
        <h2 id="avail" className="font-medium">Where to watch</h2>
        <AvailabilityBadge availability={av} />
        <ul className="mt-2 text-sm">
          {av.items.map((i) => (
            <li key={`${i.provider_key}-${i.access_type}`}>
              {i.provider} · {i.label} · {i.freshness.replaceAll("_", " ").toLowerCase()} · checked{" "}
              {Math.round(i.checked_hours_ago)} h ago{i.counts_as_available ? "" : " (not counted as available)"}
            </li>
          ))}
        </ul>
      </section>
      {t.watch_state && ["LIKED", "DISLIKED"].includes(t.watch_state) && (
        <p className="mt-4 text-sm">
          <Link href={`/taste?title=${t.id}&kind=DEBRIEF`} className="underline">Tell me why (short debrief)</Link>
        </p>
      )}
      {t.overview && <p className="mt-4">{t.overview}</p>}
      <form action={act} className="mt-4 flex flex-wrap gap-2" aria-label="Your feedback">
        {ACTIONS.map(([value, label]) => (
          <button key={value} name="event_type" value={value} type="submit"
            className="rounded border border-neutral-400 px-3 py-1 text-sm">{label}</button>
        ))}
      </form>
      <section aria-labelledby="evidence" className="mt-6 text-sm">
        <h2 id="evidence" className="font-medium">Evidence</h2>
        <p>{String((t.experience as { note?: string }).note ?? "")}</p>
        <p>{String((t.quality as { note?: string }).note ?? "")}</p>
        <p className="mt-2">
          Sources:{" "}
          {t.external_links.map((l, k) => (
            <span key={l.url}>
              {k > 0 && ", "}
              <a href={l.url} rel="noreferrer" className="underline">{l.label}</a>
            </span>
          ))}
        </p>
        {t.attribution.map((a) => (
          <p key={a.source} className="mt-1 text-neutral-600 dark:text-neutral-400">{a.text}</p>
        ))}
      </section>
    </>
  );
}

export default function TitlePage({ params }: PageProps<"/titles/[id]">) {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <Suspense fallback={<p className="text-sm">Loading…</p>}>
        <Detail id={params.then((p) => p.id)} />
      </Suspense>
    </main>
  );
}
