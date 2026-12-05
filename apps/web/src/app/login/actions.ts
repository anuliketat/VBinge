"use server";

import { createClient } from "@/lib/supabase/server";

export type LoginState = { message: string } | null;

function allowed(): string[] {
  return (process.env.AUTH_ALLOWED_EMAILS ?? "")
    .split(",")
    .map((e) => e.trim().toLowerCase())
    .filter(Boolean);
}

export async function sendMagicLink(_: LoginState, formData: FormData): Promise<LoginState> {
  const email = String(formData.get("email") ?? "").trim().toLowerCase();
  // Same response either way so the form does not reveal which emails are allowed.
  const generic = { message: "If that email is allowed, a sign-in link has been sent." };
  if (!email || !allowed().includes(email)) return generic;
  const supabase = await createClient();
  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: {
      shouldCreateUser: true,
      emailRedirectTo: `${process.env.APP_ORIGIN ?? "http://localhost:3000"}/auth/callback`,
    },
  });
  if (error) return { message: "Could not send the sign-in link. Try again shortly." };
  return generic;
}
