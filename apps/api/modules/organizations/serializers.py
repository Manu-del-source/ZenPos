from django.utils.text import slugify
from rest_framework import serializers

from .models import Organization


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = (
            "id",
            "name",
            "slug",
            "currency",
            "timezone",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "slug", "is_active", "created_at", "updated_at")


class PlatformOrganizationOnboardSerializer(serializers.Serializer):
    """The platform-only payload used to provision a business and its owner."""

    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField(max_length=80, required=False, allow_blank=True)
    currency = serializers.RegexField(r"^[A-Z]{3}$", default="KES")
    timezone = serializers.CharField(max_length=64, default="Africa/Nairobi")
    branch_name = serializers.CharField(max_length=255)
    branch_code = serializers.CharField(max_length=32)
    admin_username = serializers.CharField(max_length=150)
    admin_email = serializers.EmailField()

    def validate_admin_email(self, value):
        return value.strip().lower()

    def validate(self, attrs):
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
