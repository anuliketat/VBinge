import psycopg
import pytest
from alembic import command

from .conftest import APP_SCHEMAS, alembic_cfg, sync_url

pytestmark = pytest.mark.integration

SCHEMA_LIST = ",".join(f"'{s}'" for s in APP_SCHEMAS)


def test_up_down_up_roundtrip():
    cfg = alembic_cfg()
    command.downgrade(cfg, "base")
    with psycopg.connect(sync_url()) as c:
        n = c.execute(
            f"select count(*) from pg_tables where schemaname in ({SCHEMA_LIST}) "
            "and tablename <> 'alembic_version'"
        ).fetchone()[0]
        assert n == 0
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def test_every_app_table_has_rls_enabled(conn):
    rows = conn.execute(
        f"""select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace
            where c.relkind in ('r','p') and n.nspname in ({SCHEMA_LIST}) and not c.relrowsecurity"""
    ).fetchall()
    assert rows == []


def test_no_policies_defined(conn):
    n = conn.execute(
        f"select count(*) from pg_policies where schemaname in ({SCHEMA_LIST})"
    ).fetchone()[0]
    assert n == 0


def test_app_tables_not_in_public(conn):
    assert (
        conn.execute(
            "select count(*) from pg_tables where schemaname='public' and tablename <> 'alembic_version'"
        ).fetchone()[0]
        == 0
    )


def test_anon_and_authenticated_have_no_access(conn):
    for role in ("anon", "authenticated"):
        conn.execute(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{role}') "
            f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
        )
    # re-run the finalize step through a fresh upgrade so revokes apply to now-existing roles
    command.downgrade(alembic_cfg(), "base")
    command.upgrade(alembic_cfg(), "head")
    with psycopg.connect(sync_url(), autocommit=True) as c:
        for role in ("anon", "authenticated"):
            ok = c.execute(
                "select has_table_privilege(%s, 'taste.user_profiles', 'SELECT')", (role,)
            ).fetchone()[0]
            assert ok is False, role
            assert (
                c.execute("select has_schema_privilege(%s, 'taste', 'USAGE')", (role,)).fetchone()[
                    0
                ]
                is False
            )


def test_updated_at_trigger_touches_row(conn):
    conn.execute(
        "insert into taste.user_profiles (auth_user_id, email) values (gen_random_uuid(), 'a@x.test')"
    )
    before = conn.execute("select updated_at from taste.user_profiles").fetchone()[0]
    conn.execute("select pg_sleep(0.05)")
    conn.execute("update taste.user_profiles set region='IN'")
    after = conn.execute("select updated_at from taste.user_profiles").fetchone()[0]
    assert after > before
    conn.execute("delete from taste.user_profiles")


def test_hard_constraints_must_be_user_set(conn):
    pid = conn.execute(
        "insert into taste.user_profiles (auth_user_id, email) values "
        "(gen_random_uuid(), 'b@x.test') returning id"
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "insert into taste.preference_constraints (profile_id, kind, rule, user_set) "
            "values (%s, 'HARD', '{}', false)",
            (pid,),
        )
    conn.execute("delete from taste.user_profiles where id=%s", (pid,))


def test_external_id_unique(conn):
    conn.execute(
        "insert into evidence.sources (key, provider, dataset_or_api) values ('t','t','t') "
        "on conflict do nothing"
    )
    src = conn.execute("select id from evidence.sources where key='t'").fetchone()[0]
    tid = conn.execute(
        "insert into catalog.media_titles (media_type, canonical_title) "
        "values ('MOVIE','X') returning id"
    ).fetchone()[0]
    q = (
        "insert into catalog.media_external_ids (media_title_id, namespace, external_id, source_id,"
        " match_method, match_confidence) values (%s,'tmdb_movie','1',%s,'exact',1)"
    )
    conn.execute(q, (tid, src))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(q, (tid, src))
    conn.execute("delete from catalog.media_external_ids where media_title_id=%s", (tid,))
    conn.execute("delete from catalog.media_titles where id=%s", (tid,))
    conn.execute("delete from evidence.sources where key='t'")


def test_one_open_availability_span(conn):
    src = conn.execute(
        "insert into evidence.sources (key, provider, dataset_or_api) values "
        "('t2','t','t') returning id"
    ).fetchone()[0]
    tid = conn.execute(
        "insert into catalog.media_titles (media_type, canonical_title) values "
        "('MOVIE','Y') returning id"
    ).fetchone()[0]
    pid = conn.execute(
        "insert into availability.providers (provider_key, display_name) values "
        "('NETFLIX','Netflix') returning id"
    ).fetchone()[0]
    q = (
        "insert into availability.observations (media_title_id, provider_id, country_code, access_type,"
        " state, source_id, first_observed_at, last_confirmed_at, payload_hash) values "
        "(%s,%s,'IN','SUBSCRIPTION','OBSERVED_AVAILABLE',%s,now(),now(),'h')"
    )
    conn.execute(q, (tid, pid, src))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(q, (tid, pid, src))
    conn.execute("delete from availability.observations where media_title_id=%s", (tid,))
    conn.execute("delete from catalog.media_titles where id=%s", (tid,))
    conn.execute("delete from availability.providers where id=%s", (pid,))
    conn.execute("delete from evidence.sources where id=%s", (src,))
