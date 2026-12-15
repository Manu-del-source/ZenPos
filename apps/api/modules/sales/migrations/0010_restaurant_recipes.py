import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_alter_product_managers"),
        ("sales", "0009_restaurant_tables_menu"),
    ]

    operations = [
        migrations.AddField(
            model_name="saleitem",
            name="prepared_meal",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="recipe_snapshot",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="RestaurantRecipeIngredient",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quantity", models.DecimalField(max_digits=12, decimal_places=3)),
                ("ingredient", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_recipe_uses", to="catalog.product")),
                ("menu_entry", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="ingredients", to="sales.restaurantmenuentry")),
                ("unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="catalog.unit")),
            ],
            options={"ordering": ["ingredient__name", "id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantrecipeingredient",
            constraint=models.UniqueConstraint(fields=("menu_entry", "ingredient"), name="uniq_rest_recipe_ingredient"),
        ),
        migrations.AddConstraint(
            model_name="restaurantrecipeingredient",
            constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="chk_recipe_qty"),
        ),
    ]
