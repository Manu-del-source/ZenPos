"""Recipe validation and the irreversible kitchen-dispatch stock commitment."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from rest_framework.exceptions import ValidationError

from modules.catalog.models import Product
from modules.core.audit import record_audit
from modules.inventory.models import BranchStock, InventoryMovement
from modules.inventory.services import apply_stock_movement
from modules.organizations.models import BusinessUnit

from .models import RestaurantOrderItem, RestaurantRecipeIngredient
from .restaurant import restaurant_departments

REFERENCE = "restaurant_preparation"
MAX_UNIT_COST = Decimal("99999999.99")


def lock_products(ids, organization_id):
    # Avoid locking nullable joined rows; stock movements also lock products.
    locked = {
        product.pk: product
        for product in Product.all_objects.select_for_update()
        .filter(pk__in=ids, organization_id=organization_id)
        .order_by("pk")
    }
    if set(locked) != set(ids):
        raise ValidationError({"ingredients": "Choose products from this organization."})
    return locked


def validate_meal(product, organization_id):
    if (
        product.organization_id != organization_id
        or not product.is_active
        or product.deleted_at is not None
        or product.track_inventory
    ):
        raise ValidationError(
            {"ingredients": "Recipe dishes must be active, non-stocked catalogue products."}
        )


def validate_ingredient(product, organization_id, quantity, unit_id=None):
    # A recipe never consumes an untracked product, a dish, an archived item
    # or a quantity expressed in an unspecified/foreign inventory unit.
    if (
        product.organization_id != organization_id
        or not product.is_active
        or product.deleted_at is not None
        or not product.track_inventory
        or product.unit_id is None
        or product.unit.organization_id != organization_id
    ):
        raise ValidationError(
            {"ingredients": "Ingredients must be active stock products with an inventory unit."}
        )
    if unit_id is not None and product.unit_id != unit_id:
        raise ValidationError(
            {"ingredients": f"The stock unit for {product.name} changed. Update the recipe."}
        )
    if quantity <= 0 or (
        not product.unit.allows_fraction and quantity != quantity.to_integral_value()
    ):
        raise ValidationError(
            {
                "ingredients": (
                    f"Use a positive quantity in {product.unit.abbreviation} for {product.name}."
                )
            }
        )
    if product.cost_price < 0:
        raise ValidationError({"ingredients": f"Correct the negative cost for {product.name}."})


def recipe_unit_cost(snapshot):
    return sum(
        (Decimal(entry["quantity"]) * Decimal(entry["unit_cost"]) for entry in snapshot),
        Decimal("0"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def replace_recipe(entry, ingredients, *, request):
    # The caller holds the department lock; validate against fresh, locked
    # product rows in case the catalogue changed after request validation.
    if len(ingredients) > 50:
        raise ValidationError({"ingredients": "A recipe may contain at most 50 ingredients."})
    if any("ingredient" not in row or "quantity" not in row for row in ingredients):
        raise ValidationError({"ingredients": "Each ingredient needs a product and quantity."})
    ids = [row["ingredient"].pk for row in ingredients]
    if len(set(ids)) != len(ids):
        raise ValidationError({"ingredients": "Add each ingredient only once."})
    if entry.product_id in ids:
        raise ValidationError({"ingredients": "A dish cannot be its own ingredient."})
    locked = lock_products({entry.product_id, *ids}, entry.business_unit.organization_id)
    if ingredients:
        validate_meal(locked[entry.product_id], entry.business_unit.organization_id)
    rows = []
    for row in ingredients:
        ingredient = locked[row["ingredient"].pk]
        validate_ingredient(ingredient, entry.business_unit.organization_id, row["quantity"])
        rows.append(
            RestaurantRecipeIngredient(
                menu_entry=entry,
                ingredient=ingredient,
                unit_id=ingredient.unit_id,
                quantity=row["quantity"],
            )
        )
    before = [
        {"product": str(r.ingredient_id), "quantity": str(r.quantity), "unit": str(r.unit_id)}
        for r in entry.ingredients.all()
    ]
    entry.ingredients.all().delete()
    RestaurantRecipeIngredient.objects.bulk_create(rows)
    record_audit(
        action="restaurant_recipe.updated",
        entity_type="restaurant_menu_entry",
        entity_id=entry.pk,
        actor=request.user,
        request=request,
        branch=entry.business_unit.branch,
        before={"ingredients": before},
        after={
            "ingredients": [
                {
                    "product": str(r.ingredient_id),
                    "quantity": str(r.quantity),
                    "unit": str(r.unit_id),
                }
                for r in rows
            ]
        },
    )


def consume_recipe_ingredients(order, *, request, lines=None, addition=None):
    """Called with the order locked inside its OPEN -> SENT transaction.

    Deduct once, before the kitchen sees the ticket. Cancelled/failed/refunded
    meals cannot put raw ingredients back on the shelf. If nothing was
    actually used, a manager must post a physical stock correction.
    """
    unit = BusinessUnit.objects.select_for_update().get(pk=order.business_unit_id)
    if (
        unit.branch_id != order.branch_id
        or unit.organization_id != order.organization_id
        or not restaurant_departments(BusinessUnit.objects.filter(pk=unit.pk)).exists()
    ):
        raise ValidationError({"detail": "The restaurant department is unavailable."})

    # Initial dispatch supplies only OPEN lines, while an addition supplies
    # only its new lines. Never redispatch the rest of the tab.
    lines = list(order.items.order_by("id")) if lines is None else list(lines)
    by_meal = defaultdict(list)
    recipes = RestaurantRecipeIngredient.objects.filter(
        menu_entry__business_unit=unit,
        menu_entry__product_id__in=[line.product_id for line in lines],
    ).select_related("menu_entry")
    for recipe in recipes:
        by_meal[recipe.menu_entry.product_id].append(recipe)
    if not by_meal:
        return

    ids = set(by_meal)
    ids.update(recipe.ingredient_id for rows in by_meal.values() for recipe in rows)
    products = lock_products(ids, order.organization_id)
    totals = defaultdict(Decimal)
    prepared = []
    for line in lines:
        rows = by_meal.get(line.product_id)
        if not rows:
            continue
        validate_meal(products[line.product_id], order.organization_id)
        snapshot = []
        for row in rows:
            ingredient = products[row.ingredient_id]
            validate_ingredient(ingredient, order.organization_id, row.quantity, row.unit_id)
            totals[ingredient.pk] += row.quantity * line.quantity
            snapshot.append(
                {
                    "ingredient": str(ingredient.pk),
                    "name": ingredient.name,
                    "unit": ingredient.unit.abbreviation,
                    "quantity": str(row.quantity),
                    "unit_cost": str(ingredient.cost_price),
                }
            )
        if recipe_unit_cost(snapshot) > MAX_UNIT_COST:
            raise ValidationError({"ingredients": "Recipe cost is too large to bill this dish."})
        line.recipe_snapshot = snapshot
        prepared.append(line)

    # Do not borrow legacy stock or another branch's balance. The product
    # locks serialize all writers to BranchStock; every ingredient must have
    # enough real stock at this branch before any consumption is posted.
    balances = dict(
        BranchStock.objects.filter(
            branch_id=order.branch_id,
            organization_id=order.organization_id,
            product_id__in=totals,
        ).values_list("product_id", "quantity")
    )
    for product_id, quantity in sorted(totals.items()):
        product = products[product_id]
        available = balances.get(product_id, Decimal("0"))
        if available < quantity:
            raise ValidationError(
                {
                    "ingredients": (
                        f"Insufficient {product.name} at {order.branch.name}: "
                        f"need {quantity}, available {available} {product.unit.abbreviation}."
                    )
                }
            )
    for product_id, quantity in sorted(totals.items()):
        product = products[product_id]
        apply_stock_movement(
            product=product,
            quantity=-quantity,
            movement_type=InventoryMovement.MovementType.RESTAURANT_USE,
            organization=order.organization,
            branch=order.branch,
            business_unit=unit,
            reference_type=REFERENCE,
            reference_id=str(order.pk),
            actor=request.user,
            unit_cost=product.cost_price,
            notes=(
                f"Kitchen preparation for {order.order_number}"
                + (f" / addition {addition.pk}" if addition else "")
            ),
            request=request,
        )
    # Immutable recipe/cost evidence for the future sale, even if a manager
    # changes the recipe, cost or stock tracking setting before checkout.
    RestaurantOrderItem.objects.bulk_update(prepared, ["recipe_snapshot"])
