"use server";

import { revalidatePath } from "next/cache";
import { call, jsonInit } from "@/lib/call";

export type Motif = {
  label: string;
  description?: string;
  importance: number;
  features: { feature_key: string; direction: string; strength: number; explicit: boolean; user_quote: string }[];
  user_quote: string;
};
export type Proposal = {
  proposal_id: string;
  follow_up_question: string | null;
  title: string;
  proposal: {
    user_stated: { statement: string; user_quote: string }[];
    hypotheses: { statement: string; confidence: number; user_quote: string }[];
    motifs: Motif[];
    proposed_concepts: string[];
  };
};
export type InterviewState = { error?: string; proposal?: Proposal; titleId?: string; scope?: string; text?: string; done?: string } | null;

export async function submitInteraction(_prev: InterviewState, formData: FormData): Promise<InterviewState> {
  const titleId = String(formData.get("title_id") ?? "");
  const scope = String(formData.get("scope") ?? "");
  const text = String(formData.get("text") ?? "");
  const previous = formData.get("previous_proposal_id");
  const answer = formData.get("answer");
  if (!titleId || !scope) return { error: "Pick a title and say whether it is about the whole title or one sequence." };
  const r = await call<Proposal & { step: string }>(
    "/api/v1/profile/interactions",
    jsonInit("POST", {
      title_id: titleId,
      scope,
      text,
      kind: formData.get("kind") === "DEBRIEF" ? "DEBRIEF" : "INTERVIEW",
      ...(previous ? { previous_proposal_id: String(previous), answer: String(answer ?? "") } : {}),
    }),
  );
  if (!r.ok) return { error: r.message, titleId, scope, text };
  return { proposal: r.data, titleId, scope, text };
}

export async function resolveProposal(_prev: InterviewState, formData: FormData): Promise<InterviewState> {
  const proposalId = String(formData.get("proposal_id"));
  const verb = String(formData.get("verb"));
  const labels: Record<string, string> = {};
  const original = JSON.parse(String(formData.get("original_labels") ?? "[]")) as string[];
  original.forEach((orig, i) => {
    const v = String(formData.get(`label_${i}`) ?? "").trim();
    if (v && v !== orig) labels[String(i)] = v;
  });
  const action = verb === "REJECT" ? "REJECT" : Object.keys(labels).length ? "EDIT" : "ACCEPT";
  const r = await call<{ state: string; profile_version: number }>(
    "/api/v1/profile/confirm",
    jsonInit("POST", { proposal_id: proposalId, action, ...(action === "EDIT" ? { labels } : {}) }),
  );
  revalidatePath("/profile");
  if (!r.ok) return { error: r.message };
  return {
    done:
      r.data.state === "REJECTED"
        ? "Discarded. Your profile was not changed."
        : `Saved as profile version ${r.data.profile_version}.`,
  };
}
