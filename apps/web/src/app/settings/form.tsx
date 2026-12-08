"use client";

import { useActionState } from "react";
import { PROVIDERS, type ProfileOut } from "@/lib/types";
import { saveSettings, type SaveState } from "./actions";

export function SettingsForm({ profile }: { profile: ProfileOut }) {
  const [state, action, pending] = useActionState<SaveState, FormData>(saveSettings, null);
  const excl = (kind: string) =>
    profile.constraints.filter((c) => (c.rule as { exclude?: string }).exclude === kind)
      .map((c) => (c.rule as { value: string }).value).join(", ");
  return (
    <form action={action} className="mt-4 flex flex-col gap-5">
      <fieldset className="flex flex-col gap-2">
        <legend className="font-medium">Services you pay for</legend>
        {Object.entries(PROVIDERS).map(([key, name]) => (
          <label key={key} className="flex items-center gap-2">
            <input type="checkbox" name="providers" value={key} defaultChecked={profile.subscriptions.includes(key)} />
            {name}
          </label>
        ))}
      </fieldset>
      <div className="flex flex-col gap-1">
        <label htmlFor="languages" className="font-medium">Languages (comma separated codes, e.g. hi, en)</label>
        <input id="languages" name="languages" defaultValue={profile.languages.join(", ")}
          className="rounded border border-neutral-400 bg-transparent px-3 py-2" />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="excluded_genres" className="font-medium">Never show these genres</label>
        <input id="excluded_genres" name="excluded_genres" defaultValue={excl("genre")}
          className="rounded border border-neutral-400 bg-transparent px-3 py-2" />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="excluded_keywords" className="font-medium">Never show titles about</label>
        <input id="excluded_keywords" name="excluded_keywords" defaultValue={excl("keyword")}
          className="rounded border border-neutral-400 bg-transparent px-3 py-2" />
      </div>
      <button type="submit" disabled={pending}
        className="self-start rounded bg-neutral-900 px-4 py-2 text-white disabled:opacity-60 dark:bg-neutral-100 dark:text-neutral-900">
        {pending ? "Saving…" : "Save"}
      </button>
      {state && <p role={state.error ? "alert" : "status"}>{state.message}</p>}
    </form>
  );
}
