from django.db import models

from modules.core.models import BaseModel


class Organization(BaseModel):
    """The business tenant. One organization may operate several business units."""

    class BusinessType(models.TextChoices):
        RETAIL = "RETAIL", "Retail"
        RESTAURANT = "RESTAURANT", "Restaurant"
        HYBRID = "HYBRID", "Retail and restaurant"

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=80, unique=True)
    currency = models.CharField(
        max_length=3,
        default="KES",
        help_text="ISO 4217 code. Kenyan Shilling by default.",
    )
    timezone = models.CharField(max_length=64, default="Africa/Nairobi")
    tax_pin = models.CharField(max_length=32, blank=True, default="")
    vat_registered = models.BooleanField(null=True, blank=True)
    receipt_pin = models.CharField(max_length=32, blank=True, default="")
    receipt_footer = models.CharField(max_length=240, blank=True, default="")
    business_type = models.CharField(
        max_length=16,
        choices=BusinessType.choices,
        default=BusinessType.RETAIL,
        help_text="Controls which operational modules are available to this business.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class BusinessUnit(BaseModel):
    """An independently operated department inside one branch.

    Units share the organization's catalogue and branch stock ledger. They
    provide an operational/reporting dimension; they do not own duplicate
    copies of products or inventory.
    """

    class UnitType(models.TextChoices):
        RETAIL = "RETAIL", "Retail"
        RESTAURANT = "RESTAURANT", "Restaurant"
        BAKERY = "BAKERY", "Bakery"
        BUTCHERY = "BUTCHERY", "Butchery"
        CAFE = "CAFE", "Café"
        DELIVERY = "DELIVERY", "Delivery"
        OTHER = "OTHER", "Other"

    organization = models.ForeignKey(
        Organization,
        related_name="business_units",
        on_delete=models.CASCADE,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="business_units",
        on_delete=models.CASCADE,
    )
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=32)
    unit_type = models.CharField(max_length=16, choices=UnitType.choices)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["branch__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "code"],
                name="uniq_business_unit_branch_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organization", "branch", "is_active"],
                name="idx_bunit_org_branch_active",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.branch.code})"
