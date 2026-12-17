"""One-time first-installation bootstrap for the platform administrator.

ZenPOS is licensed as one independent installation per client. The very first
account is the *platform* administrator — ``is_superuser=True``,
``is_staff=True``, ``organization=None`` — who signs in to ``/super-admin``
and onboards the business owner through the existing platform onboarding
surface. This command never creates an organisation, an owner account or any
tenant role; it only ever creates that single platform account, and only once.

Race safety: the existence check and the insert share one transaction that
first takes a PostgreSQL transaction-level advisory lock keyed by the fixed,
application-specific ``BOOTSTRAP_SUPERUSER_LOCK_KEY`` below. Two concurrent
invocations therefore serialise: the second waits, then sees the superuser
the first committed and refuses. The key is ASCII ``"ZenPOS"``
(``0x5A656E504F53``) so it can never collide with another application's
advisory keys on a shared cluster. On a non-PostgreSQL backend (a test
database that has no advisory locks) the check-and-create still runs inside
one atomic block, which is what the tests rely on; production self-hosted
deployments are always PostgreSQL (see ``config/settings.py``).

The password is read interactively with ``getpass`` and confirmed. It is
never accepted as a command-line argument and never printed. Before anything
is written it is validated against Django's configured password validators.
"""

import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, connection, transaction

from modules.accounts.models import User

# Fixed, documented, application-specific advisory lock key: the ASCII bytes
# of "ZenPOS" read as a big-endian integer. Do not change it: changing it
# would let two bootstrap invocations hold different keys and run at once.
BOOTSTRAP_SUPERUSER_LOCK_KEY = 0x5A656E504F53


class Command(BaseCommand):
    help = (
        "Interactively create the first platform superuser (no organisation) "
        "for a fresh installation. Refuses to run if a superuser already "
        "exists; never accepts a password argument."
    )

    def add_arguments(self, parser):
        # Convenience only, mirroring createsuperuser: anything not supplied
        # is prompted for. The password deliberately has no argument at all.
        parser.add_argument("--username", help="Platform administrator username.")
        parser.add_argument("--email", help="Platform administrator email address.")

    def handle(self, *args, **options):
        # Fast refusal before asking for a password; the authoritative check
        # happens again inside the locked transaction below.
        if User.objects.filter(is_superuser=True).exists():
            raise CommandError(
                "A platform superuser already exists. This command only runs "
                "once, on a fresh installation, and will not create or modify "
                "any other account."
            )

        try:
            username = options.get("username") or input("Username: ").strip()
            if not username:
                raise CommandError("A username is required.")
            email = options.get("email")
            if email is None:
                email = input("Email: ").strip()

            password = getpass.getpass("Password: ")
            confirmation = getpass.getpass("Confirm password: ")
        except (EOFError, KeyboardInterrupt) as exc:
            raise CommandError("Bootstrap cancelled; no account was created.") from exc

        if password != confirmation:
            raise CommandError("Passwords do not match; no account was created.")

        # Validate against the configured AUTH_PASSWORD_VALIDATORS using the
        # attributes the account will actually have (similarity checks).
        candidate = User(username=username, email=email)
        try:
            validate_password(password, user=candidate)
        except ValidationError as exc:
            raise CommandError(
                "Password rejected: " + " ".join(exc.messages) + " No account was created."
            ) from None

        with transaction.atomic():
            self._acquire_bootstrap_lock()
            # Authoritative one-time check, taken under the lock.
            if User.objects.filter(is_superuser=True).exists():
                raise CommandError(
                    "A platform superuser already exists; refusing to create another."
                )
            if User.objects.filter(username=username).exists():
                raise CommandError(f'Username "{username}" is already taken.')
            try:
                user = User.objects.create_superuser(
                    username=username,
                    email=email,
                    password=password,
                    is_staff=True,
                    is_superuser=True,
                    is_active=True,
                    organization=None,
                )
            except IntegrityError as exc:
                raise CommandError(
                    f'Username "{username}" is already taken; no account was created.'
                ) from exc

        self.stdout.write(
            self.style.SUCCESS(f'Platform superuser "{user.username}" created successfully.')
        )

    def _acquire_bootstrap_lock(self):
        """Hold the one-time bootstrap lock until this transaction ends.

        ``pg_advisory_xact_lock`` is transaction-scoped: it is released
        automatically at COMMIT or ROLLBACK, so a failed attempt never leaves
        the installation locked. Backends without advisory locks (not
        PostgreSQL) skip it — the check-and-create above still runs in a
        single atomic block, and production is always PostgreSQL.
        """
        if connection.vendor != "postgresql":
            return
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [BOOTSTRAP_SUPERUSER_LOCK_KEY])
