import { Suspense } from "react";
import { apiFetch } from "@/lib/api";
import { signOut } from "./actions";

type Profile = { email: string; region: string; profile_version: number; subscriptions: string[] };

async function ProfileSummary() {
  let profile: Profile | null = null;
  let problem: string | null = null;
  try {
    const res = await apiFetch("/api/v1/profile");
    if (res.ok) profile = await res.json();
    else if (res.status === 403) problem = "This account is not on the allowlist.";
    else problem = "The API returned an error. Check that the backend is running.";
  } catch {
    problem = "Could not reach the API. Start it with `make dev`.";
  }
  return (
    <>
      {problem && <p role="alert" className="mt-4">{problem}</p>}
      {profile && (
        <section className="mt-4 text-sm">
          <h2 className="font-medium">Signed in as {profile.email}</h2>
          <p>Region {profile.region} · taste profile v{profile.profile_version} (empty) ·{" "}
            {profile.subscriptions.length} subscribed services</p>
          <p className="mt-2 text-neutral-600 dark:text-neutral-400">
            Your feed appears here once catalogue and taste are set up (later milestones).
          </p>
        </section>
      )}
    </>
  );
}

export default function Home() {
  return (
    <main className="mx-auto max-w-2xl p-6">
      <h1 className="text-2xl font-semibold">Must-Watch</h1>
      <Suspense fallback={<p className="mt-4 text-sm">Loading…</p>}>
        <ProfileSummary />
      </Suspense>
      <form action={signOut} className="mt-6">
        <button type="submit" className="rounded border border-neutral-400 px-3 py-1 text-sm">Sign out</button>
      </form>
    </main>
  );
}
