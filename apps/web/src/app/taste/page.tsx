import Link from "next/link";
import { Suspense } from "react";
import { call } from "@/lib/call";
import { Interview } from "./interview";

type Anchors = {
  anchors: { title_id: string; title: string; stance: string }[];
  positives: number; contrasts: number; target_min: number; target_max: number; ready: boolean;
};

async function Panel({ sp }: { sp: Promise<{ title?: string; kind?: string }> }) {
  const { title, kind } = await sp;
  const r = await call<Anchors>("/api/v1/profile/anchors");
  if (!r.ok) return <p role="alert">{r.message}</p>;
  const a = r.data;
  return (
    <>
      <section aria-labelledby="anchors">
        <h2 id="anchors" className="font-medium">Anchor titles ({a.anchors.length} of {a.target_min}–{a.target_max})</h2>
        <p className="text-sm">
          {a.positives} loved · {a.contrasts} not for you.{" "}
          {a.ready ? "Enough to start." : "Aim for 3–5 you loved and 2–3 you didn't, by marking titles on their pages."}{" "}
          <Link href="/search" className="underline">Find titles</Link>
        </p>
        <ul className="mt-2 text-sm">
          {a.anchors.map((x) => <li key={x.title_id}>{x.stance === "POSITIVE" ? "＋" : "−"} {x.title}</li>)}
        </ul>
      </section>
      <h2 className="mt-6 font-medium">{kind === "DEBRIEF" ? "After-watch debrief" : "Tell me about a title"}</h2>
      <Interview anchors={a.anchors} initialTitle={title} kind={kind === "DEBRIEF" ? "DEBRIEF" : "INTERVIEW"} />
    </>
  );
}

export default function TastePage({ searchParams }: PageProps<"/taste">) {
  const sp = searchParams.then((s) => ({
    title: typeof s.title === "string" ? s.title : undefined,
    kind: typeof s.kind === "string" ? s.kind : undefined,
  }));
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Your taste</h1>
      <Suspense fallback={<p className="mt-4 text-sm">Loading…</p>}>
        <Panel sp={sp} />
      </Suspense>
    </main>
  );
}
