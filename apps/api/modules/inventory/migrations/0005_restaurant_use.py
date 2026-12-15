from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0004_inventorymovement_business_unit")]

    operations = [
        migrations.AlterField(
            model_name="inventorymovement",
            name="movement_type",
            field=models.CharField(
                choices=[
                    ("OPENING_BALANCE", "Opening balance"),
                    ("PURCHASE_RECEIPT", "Purchase receipt"),
                    ("SALE", "Sale"),
                    ("RESTAURANT_USE", "Restaurant preparation"),
                    ("RETURN", "Return"),
                    ("TRANSFER_OUT", "Transfer out"),
                    ("TRANSFER_IN", "Transfer in"),
                    ("ADJUSTMENT", "Adjustment"),
                    ("DAMAGE", "Damage"),
                    ("STOCK_COUNT", "Stock count"),
                    ("OTHER", "Other"),
                ],
                db_index=True,
                max_length=20,
            ),
        ),
    ]
