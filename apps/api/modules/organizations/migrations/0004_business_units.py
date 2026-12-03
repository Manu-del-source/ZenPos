import uuid

from django.db import migrations, models
import django.db.models.deletion


def seed_default_business_units(apps, schema_editor):
    Organization = apps.get_model("organizations", "Organization")
    Branch = apps.get_model("branches", "Branch")
    BusinessUnit = apps.get_model("organizations", "BusinessUnit")

    for organization in Organization.objects.all().iterator():
        if organization.business_type == "RESTAURANT":
            definitions = [("Restaurant", "restaurant", "RESTAURANT")]
        elif organization.business_type == "HYBRID":
            definitions = [
                ("Supermarket", "supermarket", "RETAIL"),
                ("Restaurant", "restaurant", "RESTAURANT"),
            ]
        else:
            definitions = [("Retail", "retail", "RETAIL")]

        for branch in Branch.objects.filter(organization_id=organization.pk).iterator():
            for name, code, unit_type in definitions:
                BusinessUnit.objects.get_or_create(
                    branch_id=branch.pk,
                    code=code,
                    defaults={
                        "id": uuid.uuid4(),
                        "organization_id": organization.pk,
                        "name": name,
                        "unit_type": unit_type,
                        "is_active": True,
                    },
                )


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0003_remove_clerk_organization_identity"),
        ("branches", "0003_till_cashsession_cashmovement_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="business_type",
            field=models.CharField(
                choices=[
                    ("RETAIL", "Retail"),
                    ("RESTAURANT", "Restaurant"),
                    ("HYBRID", "Retail and restaurant"),
                ],
                default="RETAIL",
                help_text="Controls which operational modules are available to this business.",
                max_length=16,
            ),
        ),
        migrations.CreateModel(
            name="BusinessUnit",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=120)),
                ("code", models.SlugField(max_length=32)),
                ("unit_type", models.CharField(
                    choices=[
                        ("RETAIL", "Retail"),
                        ("RESTAURANT", "Restaurant"),
                        ("BAKERY", "Bakery"),
                        ("BUTCHERY", "Butchery"),
                        ("CAFE", "Café"),
                        ("DELIVERY", "Delivery"),
                        ("OTHER", "Other"),
                    ],
                    max_length=16,
                )),
                ("is_active", models.BooleanField(default=True)),
                ("branch", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="business_units",
                    to="branches.branch",
                )),
                ("organization", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="business_units",
                    to="organizations.organization",
                )),
            ],
            options={
                "ordering": ["branch__name", "name"],
            },
        ),
        migrations.AddConstraint(
            model_name="businessunit",
            constraint=models.UniqueConstraint(
                fields=("branch", "code"),
                name="uniq_business_unit_branch_code",
            ),
        ),
        migrations.AddIndex(
            model_name="businessunit",
            index=models.Index(
                fields=["organization", "branch", "is_active"],
                name="idx_bunit_org_branch_active",
            ),
        ),
        migrations.RunPython(seed_default_business_units, migrations.RunPython.noop),
    ]
