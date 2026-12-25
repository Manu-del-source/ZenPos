"""Server-side authorization.

Permission codes are data, seeded by migration (see
``accounts/migrations/0003_seed_rbac.py``). This module is the single place that
answers the question "may this user do this?", for every view in the project.

Two questions are deliberately kept apart:

* **what** a user may do is answered here, from their roles;
* **where** they may do it is answered by
  ``modules.core.mixins.BranchScopedMixin``, from their branch access.

A view declares what it needs::

    class ProductViewSet(viewsets.ModelViewSet):
        required_permissions = ("products.view",)
        required_permissions_by_action = {
            "create": ("products.create",),
            ...
        }

``HasPermission`` is the project-wide default permission class, so a view that
declares nothing still requires an authenticated user. Forgetting to declare a
permission therefore fails *closed* — you get an authenticated-user check, not
an open endpoint.
"""

from django.db.models import Q
from rest_framework.permissions import BasePermission

from modules.organizations.models import Organization

from .models import Permission, RolePermission, UserRole


def permission_codes_for(user):
    """Every permission code the user holds, at any branch scope.

    This is what the client is *shown* — it exists so the POS and back-office can
    hide what the user cannot do. It is not the enforcement path: the server
    re-checks on every request, and it is the only thing that decides.

    Reads through the reverse relations, so callers can
    ``prefetch_related("user_roles__role__permissions")`` and avoid a query per
    user when serializing a list.
    """
    if not getattr(user, "is_authenticated", False):
        return set()

    if getattr(user, "is_superuser", False):
        return set(Permission.objects.values_list("code", flat=True))

    codes = set()
    for link in user.user_roles.all():
        codes.update(permission.code for permission in link.role.permissions.all())
    return codes


def user_has_permission(user, code, branch_id=None):
    """Whether the user holds ``code``, optionally at one specific branch.

    ``branch_id=None`` asks the unscoped question — "can this person ever do
    this?" — which is what a view-level check needs before it knows which branch
    is being touched. Naming a branch is stricter: it requires either an
    organization-wide grant or a grant at exactly that branch.
    """
    if not getattr(user, "is_authenticated", False):
        return False

    # Platform staff bypass the role tables. There is deliberately no API path
    # that grants superuser, so this cannot be self-granted.
    if getattr(user, "is_superuser", False):
        return True

    links = UserRole.objects.filter(user=user)
    if branch_id is not None:
        links = links.filter(Q(branch_id__isnull=True) | Q(branch_id=branch_id))

    return RolePermission.objects.filter(
        role_id__in=links.values("role_id"),
        permission__code=code,
    ).exists()


def user_has_permission_at_branch(user, code, branch_id):
    """Check a permission at one branch; None means organization-wide only."""
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    links = UserRole.objects.filter(user=user)
    if branch_id is None:
        links = links.filter(branch_id__isnull=True)
    else:
        links = links.filter(Q(branch_id__isnull=True) | Q(branch_id=branch_id))
    return RolePermission.objects.filter(
        role_id__in=links.values("role_id"), permission__code=code
    ).exists()


def accessible_branch_ids(user):
    """Branches the user may work in, or ``None`` when they are unrestricted.

    ``None`` means head office: a user with no ``UserBranchAccess`` rows is not
    posted anywhere in particular and therefore works wherever their roles
    apply. An empty list is different — it means the account is posted nowhere
    and must not be treated as unrestricted.

    This is the *where* half of authorization, shared by every branch-scoped
    workflow so the rule is written once.
    """
    if not getattr(user, "is_authenticated", False):
        return []
    if getattr(user, "is_superuser", False):
        return None
    ids = list(user.branch_access.values_list("branch_id", flat=True))
    return ids or None


def user_may_operate_at_branch(user, branch_id) -> bool:
    """Whether the user is posted to ``branch_id`` (or unrestricted)."""
    if not getattr(user, "is_authenticated", False):
        return False
    ids = accessible_branch_ids(user)
    return ids is None or branch_id in ids


def branch_access_error(branch) -> str:
    """An actionable message for a branch the user is not posted to."""
    name = getattr(branch, "name", "that branch")
    return (
        f"You are not posted to {name}. Ask an administrator to add that branch "
        "to your branch access, or work in a branch you are assigned to."
    )


def branch_permission_error(code: str, branch) -> str:
    """An actionable message for a permission missing at one branch."""
    name = getattr(branch, "name", "that branch")
    return (
        f"Permission {code} is not granted at {name}. Ask an administrator to grant "
        f"it to your role at that branch; stock for {name} cannot be changed without it."
    )


def organization_wide_permission_error(
    code: str, subject: str = "organization-wide changes"
) -> str:
    """An actionable message for a permission missing at head-office scope."""
    return (
        f"{subject.capitalize()} require {code} granted organization-wide "
        "(a role with no branch restriction). Choose a specific branch you are "
        "posted to, or ask an administrator for the organization-wide grant."
    )


def tenant_is_active(user) -> bool:
    """Whether the user's organization is still accepting business.

    Platform accounts belong to no organization, and the switch only exists to
    stop a tenant — never the platform itself — so they always pass.
    """
    organization_id = getattr(user, "organization_id", None)
    if organization_id is None:
        return True
    return Organization.objects.filter(pk=organization_id, is_active=True).exists()


def required_permissions(view):
    """The permission codes a view demands for the action being performed."""
    action = getattr(view, "action", None)
    by_action = getattr(view, "required_permissions_by_action", None) or {}

    if action and action in by_action:
        return tuple(by_action[action])

    return tuple(getattr(view, "required_permissions", None) or ())


class HasPermission(BasePermission):
    """Authentication, plus every permission the view declares.

    Set as ``DEFAULT_PERMISSION_CLASSES`` in settings. A view with no
    ``required_permissions`` still requires an authenticated user.
    """

    message = "You do not have permission to perform this action."

    def has_permission(self, request, view):
        # A mobile scanner session authenticates *as* its cashier (so scanner
        # views can scope by cashier), but it is not the cashier: it must
        # never reach an ordinary view — catalogue, customers, payments,
        # reports or admin. Scanner views opt in with IsScannerSession and
        # do not use this class. Checked by duck type so accounts does not
        # import the scanner module it sits below.
        if getattr(getattr(request, "auth", None), "is_scanner_session", False):
            return False

        user = request.user
        if not getattr(user, "is_authenticated", False):
            return False

        # A deactivated account stops working the moment the flag flips: a
        # held access token is a key, not a person, and the refresh path is
        # separately refused in the token views.
        if not getattr(user, "is_active", False):
            return False

        # A suspended tenant stops working for every one of its users, for
        # the same reason.
        if not tenant_is_active(user):
            return False

        # Branch scope is not resolved here: at this point the view does not yet
        # know which branch is being touched. A branch-scoped *write* is checked
        # against the payload by BranchScopedMixin, and a branch-scoped *read* is
        # filtered by the same mixin's queryset.
        return all(user_has_permission(user, code) for code in required_permissions(view))

    def has_object_permission(self, request, view, obj):
        """Require each permission to be granted at the object's branch."""
        branch_fields = getattr(view, "branch_fields", None)
        branch_field = getattr(view, "branch_field", None)
        if not branch_fields and not branch_field:
            return True
        fields = tuple(branch_fields or (branch_field,))
        branch_ids = []
        for field in fields:
            target = obj
            for part in field.split("__"):
                if part == "id":
                    continue
                target = getattr(target, part, None)
                if target is None:
                    break
            if field == "id":
                branch_id = getattr(obj, "pk", None)
            elif target is None:
                branch_id = None
            else:
                branch_id = getattr(target, "pk", None)
            branch_ids.append(branch_id)

        # Inter-branch operations require the permission at both endpoints.
        return all(
            user_has_permission_at_branch(request.user, code, branch_id)
            for code in required_permissions(view)
            for branch_id in branch_ids
        )
