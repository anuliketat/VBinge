"use server";

import { revalidatePath } from "next/cache";
import { call, jsonInit } from "@/lib/call";

export type SaveState = { message: string; error: boolean } | null;

const split = (v: FormDataEntryValue | null) =>
  String(v ?? "").split(",").map((s) => s.trim()).filter(Boolean);

export async function saveSettings(_prev: SaveState, formData: FormData): Promise<SaveState> {
  const subs = await call<{ eligible_titles: number }>(
    "/api/v1/profile/subscriptions",
    jsonInit("PUT", { providers: formData.getAll("providers").map(String) }),
  );
  if (!subs.ok) return { message: subs.message, error: true };
  const cons = await call("/api/v1/profile/constraints", jsonInit("PUT", {
    languages: split(formData.get("languages")),
    excluded_genres: split(formData.get("excluded_genres")),
    excluded_keywords: split(formData.get("excluded_keywords")),
  }));
  if (!cons.ok) return { message: cons.message, error: true };
  revalidatePath("/settings");
  return { message: `Saved. ${subs.data.eligible_titles} titles are currently watchable on your services.`, error: false };
}
