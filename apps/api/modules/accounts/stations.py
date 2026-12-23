"""Cashier restrictions are resolved from the employee on every request."""
from rest_framework.exceptions import PermissionDenied

from .models import Employee


def station(user):
    if not getattr(user, "pk", None) or user.is_superuser:
        return None
    employee = Employee.objects.select_related("assigned_unit", "assigned_till", "branch").filter(
        user_id=user.pk
    ).first()
    if not employee or not (employee.assigned_unit_id or employee.assigned_till_id):
        return None
    unit, till = employee.assigned_unit, employee.assigned_till
    if (
        not unit or not employee.branch or not employee.branch.is_active
        or employee.status != Employee.Status.ACTIVE
        or employee.organization_id != user.organization_id
        or employee.branch.organization_id != user.organization_id
        or any(
            not item.is_active or item.organization_id != user.organization_id
            or item.branch_id != employee.branch_id for item in (unit, till) if item is not None
        )
    ):
        raise PermissionDenied("Cashier assignment unavailable. Contact an administrator.")
    return employee


def restaurant(employee):
    return employee.assigned_unit.unit_type in ("RESTAURANT", "CAFE")


def allows_till(employee, till):
    """A floating cashier can use any active till at their assigned branch."""
    return (
        till is not None and till.is_active
        and till.branch_id == employee.branch_id
        and till.organization_id == employee.organization_id
        and (not employee.assigned_till_id or till.pk == employee.assigned_till_id)
    )


def sale_scope(employee, prefix=""):
    """Keep a floating cashier's sales/payments/returns limited to their own history."""
    scope = {
        f"{prefix}branch_id": employee.branch_id,
        f"{prefix}business_unit_id": employee.assigned_unit_id,
    }
    if employee.assigned_till_id:
        scope[f"{prefix}till_id"] = employee.assigned_till_id
    else:
        scope[f"{prefix}cashier_id"] = employee.user_id
    return scope


def check_sale(user, sale):
    employee = station(user)
    if employee and any(getattr(sale, key) != value for key, value in sale_scope(employee).items()):
        raise PermissionDenied("This sale belongs to another cashier station.")
