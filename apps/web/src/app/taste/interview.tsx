"use client";

import { useActionState } from "react";
import { resolveProposal, submitInteraction, type InterviewState } from "./actions";

type Anchor = { title_id: string; title: string };

export function Interview({ anchors, initialTitle, kind }: { anchors: Anchor[]; initialTitle?: string; kind: string }) {
  const [state, send, sending] = useActionState<InterviewState, FormData>(submitInteraction, null);
  const [result, resolve, resolving] = useActionState<InterviewState, FormData>(resolveProposal, null);
  const p = state?.proposal;
  if (result?.done) return <p role="status" className="mt-4">{result.done}</p>;
  return (
    <div className="mt-4 flex flex-col gap-6">
      <form action={send} className="flex flex-col gap-3">
        <input type="hidden" name="kind" value={kind} />
        <label htmlFor="title_id" className="font-medium">Which title?</label>
        <select id="title_id" name="title_id" required defaultValue={initialTitle ?? ""} className="rounded border border-neutral-400 bg-transparent px-2 py-2">
          <option value="" disabled>Choose one of your anchor titles</option>
          {anchors.map((a) => <option key={a.title_id} value={a.title_id}>{a.title}</option>)}
        </select>
        <fieldset className="flex flex-col gap-1">
          <legend className="font-medium">Is this about…</legend>
          <label><input type="radio" name="scope" value="WHOLE_TITLE" defaultChecked /> the whole title</label>
          <label><input type="radio" name="scope" value="SEQUENCE" /> one specific scene or sequence</label>
        </fieldset>
        <label htmlFor="text" className="font-medium">In your own words, what did you like or dislike about it?</label>
        <textarea id="text" name="text" rows={5} required minLength={3} defaultValue={state?.text}
          className="rounded border border-neutral-400 bg-transparent px-3 py-2" />
        <button type="submit" disabled={sending} className="self-start rounded bg-neutral-900 px-4 py-2 text-white disabled:opacity-60 dark:bg-neutral-100 dark:text-neutral-900">
          {sending ? "Thinking…" : "Send"}
        </button>
      </form>
      {(state?.error || result?.error) && <p role="alert">{state?.error ?? result?.error}</p>}
      {p && (
        <section aria-labelledby="proposal" className="rounded border border-neutral-300 p-4 dark:border-neutral-700">
          <h2 id="proposal" className="font-medium">What I understood about {p.title}</h2>
          <p className="text-sm text-neutral-600 dark:text-neutral-400">Nothing is saved until you accept.</p>
          <h3 className="mt-3 text-sm font-medium">You said</h3>
          <ul className="text-sm">{p.proposal.user_stated.map((s) => <li key={s.user_quote}>{s.statement} (“{s.user_quote}”)</li>)}</ul>
          <h3 className="mt-3 text-sm font-medium">My guesses — uncertain</h3>
          <ul className="text-sm">{p.proposal.hypotheses.map((h) => <li key={h.statement}>{h.statement} · {Math.round(h.confidence * 100)}% sure</li>)}</ul>
          {p.proposal.proposed_concepts.length > 0 && <p className="mt-2 text-sm">Ideas I have no category for yet: {p.proposal.proposed_concepts.join(", ")}</p>}
          <form action={resolve} className="mt-3 flex flex-col gap-3">
            <input type="hidden" name="proposal_id" value={p.proposal_id} />
            <input type="hidden" name="original_labels" value={JSON.stringify(p.proposal.motifs.map((m) => m.label))} />
            <h3 className="text-sm font-medium">Taste patterns to save (edit the names if you like)</h3>
            {p.proposal.motifs.map((m, i) => (
              <div key={m.label} className="text-sm">
                <label htmlFor={`label_${i}`} className="sr-only">Pattern {i + 1} name</label>
                <input id={`label_${i}`} name={`label_${i}`} defaultValue={m.label} className="w-full rounded border border-neutral-400 bg-transparent px-2 py-1" />
                <p className="mt-1">{m.features.map((f) => `${f.direction.toLowerCase()} ${f.feature_key}`).join(" · ")}</p>
              </div>
            ))}
            {p.proposal.motifs.length === 0 && <p className="text-sm">No clear pattern yet.</p>}
            <div className="flex gap-2">
              <button name="verb" value="ACCEPT" disabled={resolving || p.proposal.motifs.length === 0} className="rounded bg-neutral-900 px-3 py-1 text-white disabled:opacity-60 dark:bg-neutral-100 dark:text-neutral-900">Save</button>
              <button name="verb" value="REJECT" disabled={resolving} className="rounded border border-neutral-400 px-3 py-1">Discard</button>
            </div>
          </form>
          {p.follow_up_question && (
            <form action={send} className="mt-4 flex flex-col gap-2">
              <input type="hidden" name="kind" value={kind} />
              <input type="hidden" name="title_id" value={state?.titleId} />
              <input type="hidden" name="scope" value={state?.scope} />
              <input type="hidden" name="text" value={state?.text} />
              <input type="hidden" name="previous_proposal_id" value={p.proposal_id} />
              <label htmlFor="answer" className="text-sm font-medium">{p.follow_up_question}</label>
              <input id="answer" name="answer" required className="rounded border border-neutral-400 bg-transparent px-2 py-1" />
              <button type="submit" disabled={sending} className="self-start rounded border border-neutral-400 px-3 py-1 text-sm">Answer</button>
            </form>
          )}
        </section>
      )}
    </div>
  );
}
