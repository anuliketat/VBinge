"use client";

import { useActionState } from "react";
import { sendMagicLink, type LoginState } from "./actions";

export default function LoginPage() {
  const [state, action, pending] = useActionState<LoginState, FormData>(sendMagicLink, null);
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold">VBinge</h1>
      <p className="text-sm text-neutral-600 dark:text-neutral-400">Sign in with your email to continue.</p>
      <form action={action} className="flex flex-col gap-3">
        <label htmlFor="email" className="text-sm font-medium">Email</label>
        <input id="email" name="email" type="email" required autoComplete="email"
          className="rounded border border-neutral-400 bg-transparent px-3 py-2" />
        <button type="submit" disabled={pending}
          className="rounded bg-neutral-900 px-3 py-2 text-white disabled:opacity-60 dark:bg-neutral-100 dark:text-neutral-900">
          {pending ? "Sending…" : "Email me a sign-in link"}
        </button>
      </form>
      {state && <p role="status" className="text-sm">{state.message}</p>}
    </main>
  );
}
