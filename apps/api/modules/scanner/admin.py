from django.contrib import admin

from .models import ScannerEvent, ScannerPairing, ScannerSession


@admin.register(ScannerPairing)
class ScannerPairingAdmin(admin.ModelAdmin):
    list_display = ("id", "till", "cashier", "status", "expires_at", "created_at")
    list_filter = ("status", "organization")
    search_fields = ("id", "device_label")
    # Token hashes are credentials material: never editable or searchable here.
    readonly_fields = ("token_hash", "created_at", "updated_at")


@admin.register(ScannerSession)
class ScannerSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "till", "cashier", "device_label", "status", "last_seen_at")
    list_filter = ("status", "organization")
    search_fields = ("id", "device_label")
    readonly_fields = ("token_hash", "created_at", "updated_at")


@admin.register(ScannerEvent)
class ScannerEventAdmin(admin.ModelAdmin):
    list_display = ("id", "barcode", "till", "status", "outcome", "created_at")
    list_filter = ("status", "outcome", "organization")
    search_fields = ("barcode", "product_name")
    readonly_fields = ("created_at", "updated_at")
