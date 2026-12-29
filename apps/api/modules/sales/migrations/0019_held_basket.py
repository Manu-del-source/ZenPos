import uuid

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0018_receipt_details"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="HeldBasket",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("lines", models.JSONField()),
                ("recalled_at", models.DateTimeField(null=True)),
                ("cashier", models.ForeignKey(on_delete=models.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("branch", models.ForeignKey(on_delete=models.PROTECT, to="branches.branch")),
                ("business_unit", models.ForeignKey(null=True, on_delete=models.PROTECT, to="organizations.businessunit")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "indexes": [models.Index(fields=["cashier", "branch", "business_unit"], name="held_staff_branch")],
            },
        ),
    ]
