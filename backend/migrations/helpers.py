"""Shared migration helpers. `finalize()` must be called at the end of every migration that creates tables."""

from alembic import op

APP_SCHEMAS = (
    "catalog",
    "availability",
    "evidence",
    "experience",
    "taste",
    "signals",
    "reco",
    "ops",
)
_SCHEMA_LIST = ", ".join(f"'{s}'" for s in APP_SCHEMAS)


def finalize() -> None:
    """Idempotently: enable RLS (no policies) on every app table, attach updated_at triggers,
    and revoke anon/authenticated access (roles exist on Supabase, not in local test DBs)."""
    op.execute(f"""
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT n.nspname AS s, c.relname AS t, c.oid
           FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE c.relkind IN ('r','p') AND n.nspname IN ({_SCHEMA_LIST})
  LOOP
    EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.s, r.t);
    IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = r.oid AND attname = 'updated_at'
               AND NOT attisdropped) THEN
      EXECUTE format('DROP TRIGGER IF EXISTS trg_touch_updated_at ON %I.%I', r.s, r.t);
      EXECUTE format('CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON %I.%I '
                     'FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at()', r.s, r.t);
    END IF;
  END LOOP;
  FOR r IN SELECT rolname, s.sch FROM pg_roles,
           unnest(ARRAY[{_SCHEMA_LIST}]) AS s(sch) WHERE rolname IN ('anon', 'authenticated')
  LOOP
    EXECUTE format('REVOKE ALL ON SCHEMA %I FROM %I', r.sch, r.rolname);
    EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', r.sch, r.rolname);
  END LOOP;
END $$;
""")


def drop_tables(*qualified: str) -> None:
    for t in qualified:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
