"""First-install bootstrap: exactly one platform superuser, created safely.

The command is the only supported way to create the initial platform
administrator (superuser, staff, no organisation). These tests pin its
contract: interactive-only password handling, Django password validation,
one-time refusal under an existing superuser, the PostgreSQL advisory lock
that makes the check-and-create race-safe, and the guarantee that nothing
creates a default account by itself.
"""

from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from modules.accounts.management.commands.bootstrap_superuser import (
    BOOTSTRAP_SUPERUSER_LOCK_KEY,
    Command,
)
from modules.accounts.models import User
from modules.organizations.models import Organization

pytestmark = pytest.mark.django_db

RAW_PASSWORD = "vex-mulberry-42-rill"
USERNAME = "ops-root"
EMAIL = "ops@zenpos.example"


def run_bootstrap(inputs=(), passwords=(), **options):
    """Invoke the command with scripted interactive answers."""
    out = StringIO()
    with (
        patch("builtins.input", side_effect=list(inputs)),
        patch("getpass.getpass", side_effect=list(passwords)),
    ):
        call_command("bootstrap_superuser", stdout=out, **options)
    return out.getvalue()


class TestSuccessfulBootstrap:
    def test_the_initial_platform_superuser_is_created_interactively(self):
        out = run_bootstrap(
            inputs=[USERNAME, EMAIL],
            passwords=[RAW_PASSWORD, RAW_PASSWORD],
        )

        user = User.objects.get(username=USERNAME)
        assert user.is_superuser is True
        assert USERNAME in out
        # The password never appears in command output.
        assert RAW_PASSWORD not in out

    def test_the_created_account_has_no_organisation_or_tenant_role(self):
        run_bootstrap(
            inputs=[USERNAME, EMAIL],
            passwords=[RAW_PASSWORD, RAW_PASSWORD],
        )

        user = User.objects.get(username=USERNAME)
        assert user.organization_id is None
        assert user.user_roles.count() == 0
        # The command creates no organisation either.
        assert Organization.objects.count() == 0

    def test_the_created_account_is_staff_active_and_superuser(self):
        run_bootstrap(
            username=USERNAME,
            email=EMAIL,
            passwords=[
                RAW_PASSWORD,
                RAW_PASSWORD,
            ],
        )

        user = User.objects.get(username=USERNAME)
        assert user.is_staff is True
        assert user.is_active is True
        assert user.is_superuser is True

    def test_the_password_is_hashed_and_usable(self):
        run_bootstrap(
            username=USERNAME,
            email=EMAIL,
            passwords=[
                RAW_PASSWORD,
                RAW_PASSWORD,
            ],
        )

        user = User.objects.get(username=USERNAME)
        assert user.password != RAW_PASSWORD
        assert user.has_usable_password() is True
        assert user.check_password(RAW_PASSWORD) is True
        assert user.check_password("wrong-mulberry-99") is False


class TestPasswordHandling:
    def test_password_confirmation_mismatch_prevents_creation(self):
        with pytest.raises(CommandError, match="do not match"):
            run_bootstrap(
                inputs=[USERNAME, EMAIL],
                passwords=[RAW_PASSWORD, "other-mulberry-9"],
            )

        assert User.objects.count() == 0

    @pytest.mark.parametrize("bad_password", ["1234567890", "short"])
    def test_invalid_passwords_are_rejected(self, bad_password):
        with pytest.raises(CommandError, match="Password rejected"):
            run_bootstrap(
                inputs=[USERNAME, EMAIL],
                passwords=[bad_password, bad_password],
            )

        assert User.objects.count() == 0

    def test_password_is_never_a_command_line_argument(self):
        parser = Command().create_parser("manage.py", "bootstrap_superuser")
        flags = [opt for action in parser._actions for opt in action.option_strings]

        assert not any("password" in flag for flag in flags)


class TestOneTimeRefusal:
    def test_an_existing_superuser_prevents_another_account(self, platform_admin):
        with pytest.raises(CommandError, match="already exists"):
            run_bootstrap(
                inputs=["second-admin", "second@zenpos.example"],
                passwords=[RAW_PASSWORD, RAW_PASSWORD],
            )

        assert User.objects.count() == 1
        assert not User.objects.filter(username="second-admin").exists()

    def test_refusal_leaves_existing_accounts_unchanged(self, platform_admin):
        clerk = User.objects.create_user(
            username="clerk-1", password="clerk-pass-4821", email="clerk@zenpos.example"
        )
        before = {
            u.pk: (u.password, u.is_active, u.is_staff, u.is_superuser, u.organization_id)
            for u in User.objects.all()
        }

        with pytest.raises(CommandError, match="already exists"):
            run_bootstrap(
                inputs=["second-admin", "second@zenpos.example"],
                passwords=[RAW_PASSWORD, RAW_PASSWORD],
            )

        after = {
            u.pk: (u.password, u.is_active, u.is_staff, u.is_superuser, u.organization_id)
            for u in User.objects.all()
        }
        assert after == before
        assert User.objects.count() == 2
        clerk.refresh_from_db()
        assert clerk.check_password("clerk-pass-4821") is True

    def test_a_superuser_appearing_during_the_run_is_still_refused(self):
        """Simulate a concurrent bootstrap winning between prompt and lock."""

        def racing_lock(self):
            User.objects.create_superuser(username="racing-admin", password=RAW_PASSWORD)

        with patch.object(Command, "_acquire_bootstrap_lock", racing_lock):
            with pytest.raises(CommandError, match="already exists"):
                run_bootstrap(
                    inputs=[USERNAME, EMAIL],
                    passwords=[RAW_PASSWORD, RAW_PASSWORD],
                )

        # The whole refused attempt rolls back, including the racing insert
        # made inside the same transaction.
        assert User.objects.count() == 0


class TestRaceSafety:
    def test_the_check_and_create_take_the_postgresql_advisory_lock(self):
        with CaptureQueriesContext(connection) as queries:
            run_bootstrap(
                inputs=[USERNAME, EMAIL],
                passwords=[RAW_PASSWORD, RAW_PASSWORD],
            )

        # The log entry holds the rendered SQL (psycopg substitutes params),
        # so the fixed key appears inline in the statement text.
        lock_queries = [q for q in queries.captured_queries if "pg_advisory_xact_lock" in q["sql"]]
        assert lock_queries, "bootstrap must take the one-time advisory lock"
        assert str(BOOTSTRAP_SUPERUSER_LOCK_KEY) in lock_queries[0]["sql"]


def test_no_default_account_is_created_automatically(db):
    """Migrations and application startup must not seed any account."""
    assert User.objects.count() == 0
