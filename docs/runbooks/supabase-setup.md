# Supabase setup (project `vbinge`, ap-south-1)

Project ref: `qhhxnxoupretzktdsonj` · API URL: `https://qhhxnxoupretzktdsonj.supabase.co`.
Schema migrations 0001-0008 are already applied (alembic head = `0008`), so `make migrate` is a no-op.

## One-time steps (Supabase dashboard; the connector cannot change these)
1. **Database password / connection string**: Project Settings -> Database -> Connection string ->
   **Session pooler** (port 5432). Put it in the repo-root `.env` as `DATABASE_URL`
   (`postgresql+asyncpg://postgres.<ref>:<password>@<host>:5432/postgres`). Do not use the transaction
   pooler (6543).
2. **JWT verification**: Project Settings -> JWT Keys. If the project uses the legacy HS256 secret, copy it to
   `SUPABASE_JWT_SECRET`. If it uses asymmetric signing keys, leave `SUPABASE_JWT_SECRET` empty; the API
   verifies via `SUPABASE_URL/auth/v1/.well-known/jwks.json`. Also set `SUPABASE_URL`.
3. **Auth -> URL configuration**: Site URL `http://localhost:3000`; add redirect URL
   `http://localhost:3000/auth/callback`.
4. **Auth -> Sign In / Providers -> Email**: keep email enabled. After your first successful login,
   **disable "Allow new users to sign up"** so nobody else can create an account.
5. Set `AUTH_ALLOWED_EMAILS` (comma-separated) in the repo-root `.env` **and** `apps/web/.env.local`.

## Notes
- Free projects pause after ~1 week of inactivity: Dashboard -> Restore project. Until resumed, the API
  returns errors and availability goes stale (the UI shows "recheck required").
- All app tables live in non-`public` schemas with RLS enabled and no policies; only the backend (direct
  Postgres connection) touches them. Supabase's security advisor reports one INFO per table
  (`rls_enabled_no_policy`); that is intentional.
- Backups: `make backup` (needs `pg_dump` and `DATABASE_URL`).
