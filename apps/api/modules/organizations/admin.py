from django.contrib import admin

from .models import BusinessUnit, Organization


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "business_type", "currency", "timezone", "is_active")
    list_filter = ("business_type", "is_active", "currency")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(BusinessUnit)
class BusinessUnitAdmin(admin.ModelAdmin):
    list_display = ("name", "unit_type", "organization", "branch", "is_active")
    list_filter = ("unit_type", "is_active")
    search_fields = ("name", "code", "organization__name", "branch__name")
