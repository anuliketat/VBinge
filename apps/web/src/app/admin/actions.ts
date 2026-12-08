"use server";

import { revalidatePath } from "next/cache";
import { call, jsonInit } from "@/lib/call";

export async function runJob(formData: FormData) {
  await call("/api/v1/admin/jobs", jsonInit("POST", { job_type: String(formData.get("job_type") ?? "") }));
  revalidatePath("/admin");
}
