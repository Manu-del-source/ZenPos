"""Reject UPDATE, DELETE, and TRUNCATE against audit rows in PostgreSQL."""

from django.db import migrations


CREATE_FUNCTION = """
CREATE OR REPLACE FUNCTION core_reject_auditlog_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Audit log rows are append-only; % is prohibited.', TG_OP
        USING ERRCODE = '55000';
END;
$$;
"""

CREATE_TRIGGER = """
CREATE TRIGGER core_auditlog_append_only
BEFORE UPDATE OR DELETE ON core_auditlog
FOR EACH ROW EXECUTE FUNCTION core_reject_auditlog_mutation();
"""

CREATE_TRUNCATE_TRIGGER = """
CREATE TRIGGER core_auditlog_no_truncate
BEFORE TRUNCATE ON core_auditlog
FOR EACH STATEMENT EXECUTE FUNCTION core_reject_auditlog_mutation();
"""


def install_protection(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(CREATE_FUNCTION)
        cursor.execute("DROP TRIGGER IF EXISTS core_auditlog_append_only ON core_auditlog")
        cursor.execute(CREATE_TRIGGER)
        cursor.execute("DROP TRIGGER IF EXISTS core_auditlog_no_truncate ON core_auditlog")
        cursor.execute(CREATE_TRUNCATE_TRIGGER)


def remove_protection(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS core_auditlog_append_only ON core_auditlog")
        cursor.execute("DROP TRIGGER IF EXISTS core_auditlog_no_truncate ON core_auditlog")
        cursor.execute("DROP FUNCTION IF EXISTS core_reject_auditlog_mutation()")


class Migration(migrations.Migration):
    dependencies = [("core", "0002_alter_auditlog_actor")]

    operations = [migrations.RunPython(install_protection, remove_protection)]
