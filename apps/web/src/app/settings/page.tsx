import { Suspense } from "react";
import { call } from "@/lib/call";
import type { ProfileOut } from "@/lib/types";
import { SettingsForm } from "./form";

async function Form() {
  const r = await call<ProfileOut>("/api/v1/profile");
  if (!r.ok) return <p role="alert" className="mt-4">{r.message}</p>;
  return <SettingsForm profile={r.data} />;
}

export default function SettingsPage() {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <Suspense fallback={<p className="mt-4 text-sm">Loading…</p>}>
        <Form />
      </Suspense>
      <p className="mt-8 text-sm">
        <a href="/settings/export" className="underline">Download my data (JSON)</a>
      </p>
    </main>
  );
}
