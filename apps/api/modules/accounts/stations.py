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
        not unit or not till or not employee.branch or not employee.branch.is_active
        or employee.status != Employee.Status.ACTIVE
        or employee.organization_id != user.organization_id
        or employee.branch.organization_id != user.organization_id
        or any(
            not item.is_active or item.organization_id != user.organization_id
            or item.branch_id != employee.branch_id for item in (unit, till)
        )
    ):
        raise PermissionDenied("Cashier assignment unavailable. Contact an administrator.")
    return employee


def restaurant(employee):
    return employee.assigned_unit.unit_type in ("RESTAURANT", "CAFE")


def check_sale(user, sale):
    employee = station(user)
    if employee and (
        sale.business_unit_id != employee.assigned_unit_id
        or sale.till_id != employee.assigned_till_id
        or sale.branch_id != employee.branch_id
    ):
        raise PermissionDenied("This sale belongs to another cashier station.")
