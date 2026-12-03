"""Tenant onboarding: the only API path that creates an organization.

A new tenant is created with its first branch, initial business units and owner
in one transaction. The owner receives a single-use email link to choose their
own password; platform credentials are never shared with the business.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from modules.accounts.auth_lifecycle import send_password_setup_email
from modules.accounts.models import Role, User, UserRole
from modules.branches.models import Branch
from modules.core.audit import record_audit

from .models import BusinessUnit, Organization


def _default_business_units(organization, branch):
    if organization.business_type == Organization.BusinessType.RESTAURANT:
        definitions = [("Restaurant", "RESTAURANT", "RESTAURANT")]
    elif organization.business_type == Organization.BusinessType.HYBRID:
        definitions = [
            ("Supermarket", "RETAIL", "RETAIL"),
            ("Restaurant", "RESTAURANT", "RESTAURANT"),
        ]
    else:
        definitions = [("Retail", "RETAIL", "RETAIL")]

    return [
        BusinessUnit(
            organization=organization,
            branch=branch,
            name=name,
            code=code.lower(),
            unit_type=unit_type,
        )
        for name, code, unit_type in definitions
    ]


def onboard_organization(
    *,
    name,
    slug,
    currency,
    timezone,
    branch_name,
    branch_code,
    admin_username,
    admin_email,
    business_type=Organization.BusinessType.RETAIL,
    actor=None,
    request=None,
) -> Organization:
    """Create an organization, its first branch/units and owner atomically."""
    if Organization.objects.filter(slug=slug).exists():
        raise ValidationError({"slug": "An organization with this slug already exists."})
    if User.objects.filter(username=admin_username).exists():
        raise ValidationError({"admin_username": "A user with this username already exists."})
    if User.objects.filter(email__iexact=admin_email).exists():
        raise ValidationError({"admin_email": "A user with this email already exists."})

    with transaction.atomic():
        try:
            organization = Organization.objects.create(
                name=name,
                slug=slug,
                currency=currency,
                timezone=timezone,
                business_type=business_type,
            )
        except IntegrityError:
            raise ValidationError(
                {"slug": "An organization with this slug already exists."}
            ) from None

        branch = Branch.objects.create(
            organization=organization, name=branch_name, code=branch_code
        )
        BusinessUnit.objects.bulk_create(_default_business_units(organization, branch))

        user = User.objects.create_user(
            username=admin_username,
            password=None,
            email=admin_email,
            organization=organization,
            is_staff=True,
            email_verified=False,
        )
        user.set_unusable_password()
        user.save(update_fields=["password", "updated_at"])

        admin_role = Role.objects.get(name="ADMIN", organization__isnull=True)
        UserRole.objects.create(user=user, role=admin_role)

        record_audit(
            action="organization.created",
            entity_type="organization",
            entity_id=organization.pk,
            actor=actor,
            request=request,
            after={
                "name": organization.name,
                "slug": organization.slug,
                "business_type": organization.business_type,
                "first_branch": str(branch.pk),
                "business_units": [unit.code for unit in organization.business_units.all()],
                "first_admin": admin_username,
            },
        )
        transaction.on_commit(lambda: send_password_setup_email(user))

    return organization
