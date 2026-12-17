from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from modules.inventory.models import BranchStock, InventoryMovement
from modules.inventory.services import apply_stock_movement

pytestmark = pytest.mark.django_db


def create_movement(product, branch):
    return apply_stock_movement(
        product=product,
        quantity=Decimal("1.250"),
        movement_type=InventoryMovement.MovementType.ADJUSTMENT,
        branch=branch,
    )


def test_integrity_command_accepts_a_consistent_ledger(product, branch):
    create_movement(product, branch)
    output = StringIO()

    call_command("check_inventory_integrity", stdout=output)

    assert "1 branch stock balance(s), 1 movement(s) checked" in output.getvalue()


def test_integrity_command_reports_drift_between_ledger_and_balance(product, branch):
    create_movement(product, branch)
    BranchStock.objects.filter(branch=branch, product=product).update(quantity=Decimal("40.000"))
    errors = StringIO()

    with pytest.raises(CommandError, match="found 1 issue"):
        call_command("check_inventory_integrity", stderr=errors)

    assert "Branch stock drift" in errors.getvalue()


def test_integrity_command_reports_a_broken_movement_equation(product, branch):
    movement = create_movement(product, branch)
    table = connection.ops.quote_name(InventoryMovement._meta.db_table)
    quantity_after = connection.ops.quote_name("quantity_after")
    movement_id = connection.ops.quote_name("id")
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {table} SET {quantity_after} = %s WHERE {movement_id} = %s",
            [Decimal("52.000"), movement.pk],
        )
    BranchStock.objects.filter(branch=branch, product=product).update(quantity=Decimal("52.000"))
    errors = StringIO()

    with pytest.raises(CommandError, match="found 1 issue"):
        call_command("check_inventory_integrity", stderr=errors)

    assert "invalid before/delta/after equation" in errors.getvalue()


def test_inventory_movements_are_append_only(product, branch):
    movement = create_movement(product, branch)
    movement.notes = "Changed after the fact"

    with pytest.raises(TypeError, match="immutable"):
        movement.save()
    with pytest.raises(TypeError, match="immutable"):
        InventoryMovement.objects.filter(pk=movement.pk).update(notes="changed")
    with pytest.raises(TypeError, match="immutable"):
        InventoryMovement.objects.filter(pk=movement.pk).delete()
    with pytest.raises(TypeError, match="immutable"):
        InventoryMovement.objects.bulk_update([movement], ["notes"])
    with pytest.raises(TypeError, match="must be written by apply_stock_movement"):
        InventoryMovement.objects.bulk_create([movement])
