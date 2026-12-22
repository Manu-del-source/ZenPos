"""Provision the Compose runtime login after owner-only Django migrations."""

import os

import psycopg
from psycopg import sql


def main():
    password = os.environ["POSTGRES_RUNTIME_PASSWORD"]
    if len(password) < 32 or password == os.environ["POSTGRES_PASSWORD"]:
        raise SystemExit("Use an independent runtime database password of at least 32 characters.")

    with psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ.get("POSTGRES_PORT", "5432"),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    ) as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname = 'zenpos_runtime'").fetchone():
            db.execute("CREATE ROLE zenpos_runtime LOGIN")
        verifier = db.pgconn.encrypt_password(password.encode(), b"zenpos_runtime").decode()
        db.execute(
            sql.SQL(
                "ALTER ROLE zenpos_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS PASSWORD {}"
            ).format(sql.Literal(verifier))
        )
        db.execute("GRANT USAGE ON SCHEMA public TO zenpos_runtime")
        db.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO zenpos_runtime"
        )
        db.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zenpos_runtime")
        db.execute("REVOKE ALL ON core_auditlog, django_migrations FROM zenpos_runtime")
        db.execute("GRANT SELECT, INSERT ON core_auditlog TO zenpos_runtime")
        db.execute("GRANT SELECT ON django_migrations TO zenpos_runtime")
        unsafe = db.execute(
            "SELECT has_table_privilege('zenpos_runtime', 'core_auditlog', "
            "'UPDATE,DELETE,TRUNCATE,TRIGGER')"
        ).fetchone()[0]
        if unsafe:
            raise SystemExit("Runtime role has unsafe audit log privileges.")


if __name__ == "__main__":
    main()
