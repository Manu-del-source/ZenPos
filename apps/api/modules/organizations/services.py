"""Tenant onboarding: the only API path that creates an organization.

A new tenant is created with its first branch, initial business units and owner
in one transaction. The platform operator sets the owner's permanent password
at creation time. Onboarding never depends on email delivery.
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from modules.accounts.models import Role, User, UserRole
from modules.branches.models import Branch
from modules.core.audit import record_audit

from .models import Organization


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
    admin_password,
    business_type=Organization.BusinessType.RETAIL,
    actor=None,
    request=None,
) -> Organization:
    """Create an organization, first branch and directly provisioned owner atomically."""
    if Organization.objects.filter(slug=slug).exists():
        raise ValidationError({"slug": "An organization with this slug already exists."})
    if User.objects.filter(username=admin_username).exists():
        raise ValidationError({"admin_username": "A user with this username already exists."})
    if admin_email and User.objects.filter(email__iexact=admin_email).exists():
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

        user = User.objects.create_user(
            username=admin_username,
            password=admin_password,
            email=admin_email,
            organization=organization,
            is_staff=True,
            # Directly provisioned local/business accounts do not require
            # proof of control of an optional contact email before login.
            email_verified=True,
        )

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
                "first_admin": admin_username,
                "owner_provisioning": "direct",
            },
        )

    return organization
