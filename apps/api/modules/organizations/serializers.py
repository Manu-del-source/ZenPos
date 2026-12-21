from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.text import slugify
from rest_framework import serializers

from .models import BusinessUnit, Organization


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = (
            "id",
            "name",
            "slug",
            "currency",
            "timezone",
            "receipt_pin",
            "receipt_footer",
            "business_type",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id", "slug", "business_type", "is_active", "created_at", "updated_at"
        )


class BusinessUnitSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    organization = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = BusinessUnit
        fields = (
            "id", "organization", "branch", "branch_name", "name", "code",
            "unit_type", "is_active", "created_at", "updated_at",
        )
        read_only_fields = ("id", "organization", "created_at", "updated_at")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        organization = (
            getattr(self.instance, "organization", None)
            or (branch.organization if branch is not None else None)
            if getattr(user, "is_superuser", False)
            else getattr(user, "organization", None)
        )
        if organization is None or branch is None or branch.organization_id != organization.pk:
            raise serializers.ValidationError(
                {"branch": "Choose a branch belonging to the business unit's organization."}
            )
        unit_type = attrs.get("unit_type", getattr(self.instance, "unit_type", None))
        allowed = {
            Organization.BusinessType.RETAIL: {
                BusinessUnit.UnitType.RETAIL,
                BusinessUnit.UnitType.BAKERY,
                BusinessUnit.UnitType.BUTCHERY,
                BusinessUnit.UnitType.OTHER,
            },
            Organization.BusinessType.RESTAURANT: {
                BusinessUnit.UnitType.RESTAURANT,
                BusinessUnit.UnitType.CAFE,
                BusinessUnit.UnitType.DELIVERY,
                BusinessUnit.UnitType.OTHER,
            },
            Organization.BusinessType.HYBRID: set(BusinessUnit.UnitType.values),
        }
        if unit_type not in allowed.get(organization.business_type, set()):
            raise serializers.ValidationError(
                {
                    "unit_type": (
                        "This business unit is not enabled for the organization's business type."
                    )
                }
            )
        return attrs


class PlatformOrganizationOnboardSerializer(serializers.Serializer):
    """The platform-only payload used to provision a business and its owner."""

    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField(max_length=80, required=False, allow_blank=True)
    currency = serializers.RegexField(r"^[A-Z]{3}$", default="KES")
    timezone = serializers.CharField(max_length=64, default="Africa/Nairobi")
    business_type = serializers.ChoiceField(
        choices=Organization.BusinessType.choices,
        default=Organization.BusinessType.RETAIL,
    )
    branch_name = serializers.CharField(max_length=255)
    branch_code = serializers.CharField(max_length=32)
    admin_username = serializers.CharField(max_length=150)
    admin_email = serializers.EmailField(required=False, allow_blank=True, default="")
    admin_password = serializers.CharField(
        required=False, write_only=True, trim_whitespace=False, max_length=128
    )

    def validate_admin_email(self, value):
        return value.strip().lower()

    def validate(self, attrs):
        from modules.accounts.models import User

        password = attrs.get("admin_password")
        if password:
            try:
                validate_password(
                    password,
                    User(username=attrs["admin_username"], email=attrs["admin_email"]),
                )
            except DjangoValidationError as exc:
                raise serializers.ValidationError({"admin_password": exc.messages}) from exc
        elif not attrs["admin_email"]:
            raise serializers.ValidationError(
                {"admin_password": "Set a password or provide an invitation email."}
            )
        slug = attrs.get("slug") or slugify(attrs["name"])
        if not slug:
            raise serializers.ValidationError(
                {"slug": "The name does not slugify to anything; provide a slug."}
            )
        if Organization.objects.filter(slug=slug).exists():
            raise serializers.ValidationError(
                {"slug": "An organization with this slug already exists."}
            )
        attrs["slug"] = slug
        return attrs
