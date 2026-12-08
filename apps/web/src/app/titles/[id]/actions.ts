"use server";

import { revalidatePath } from "next/cache";
import { call, jsonInit } from "@/lib/call";

export async function sendFeedback(titleId: string, formData: FormData) {
  const event_type = String(formData.get("event_type") ?? "");
  await call("/api/v1/feedback", jsonInit("POST", { title_id: titleId, event_type }));
  revalidatePath(`/titles/${titleId}`);
  revalidatePath("/watchlist");
}
