"""HTTP endpoints for intelligent scan-to-inventory workflows."""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from modules.accounts.permissions import user_has_permission, user_has_permission_at_branch
from modules.branches.models import Branch
from modules.catalog.serializers import ProductSerializer
from modules.core.audit import record_audit
from modules.organizations.models import Organization
from modules.purchasing.serializers import GoodsReceivedNoteSerializer
from modules.purchasing.services import GRNPostError

from .ai import RecognitionDisabled, recognize_image
from .barcode import barcode_candidates, normalize_barcode
from .bulk import batch_payload, confirm_batch, get_or_create_batch, upsert_batch_item
from .images import cached_image_response
from .lookup import (
    clean_metadata,
    local_product_matches,
    lookup_metadata,
    product_preview,
    receiving_context,
    settings_for,
)
from .models import ReceiptScanRecord, RegistrationBatch, SharedCatalogEntry
from .receiving import ProductNotFoundForReceipt, confirm_receipt, scan_to_receipt
from .registration import (
    ProductAlreadyExists,
    assert_branch_access,
    register_product,
    registration_warnings,
)
from .serializers import (
    LookupSerializer,
    ProductIntelligenceSettingsSerializer,
    ProductRegistrationSerializer,
    ReceivingConfirmSerializer,
    ReceivingScanSerializer,
    RegistrationBatchItemSerializer,
    RegistrationBatchSerializer,
    SharedCatalogModerationSerializer,
    SharedCatalogSubmissionSerializer,
)


def _organization(request):
    organization = getattr(request.user, "organization", None)
    if organization is not None:
        return organization
    # Platform staff may explicitly act for a tenant, but never inherit a
    # tenant implicitly from a URL or a cache row.
    value = request.data.get("organization") or request.query_params.get("organization")
    if getattr(request.user, "is_superuser", False) and value:
        organization = Organization.objects.filter(pk=value, is_active=True).first()
        if organization is not None:
            return organization
        raise PermissionDenied("Organization not found.")
    raise PermissionDenied("An organization account is required for this operation.")


def _branch(organization, value):
    if value in (None, ""):
        return None
    branch = Branch.objects.filter(pk=value, organization=organization, is_active=True).first()
    if branch is None:
        raise ValidationError({"branch": "Choose an active branch from this organization."})
    return branch


def _require_any(user, *codes):
    if getattr(user, "is_superuser", False):
        return
    if not any(user_has_permission(user, code) for code in codes):
        raise PermissionDenied("You do not have permission to perform this action.")


def _has_any_at_branch(user, branch, *codes):
    if getattr(user, "is_superuser", False):
        return True
    if branch is None:
        return any(user_has_permission(user, code) for code in codes)
    return any(user_has_permission_at_branch(user, code, branch.pk) for code in codes)


def _assert_lookup_access(user, branch, *, require_branch=False):
    """Allow either catalogue or inventory viewers, within their postings."""
    if getattr(user, "is_superuser", False):
        return
    allowed = set(user.branch_access.values_list("branch_id", flat=True))
    if require_branch and allowed and branch is None:
        raise ValidationError({"branch": "Choose a branch for this stock lookup."})
    if branch is not None and allowed and branch.pk not in allowed:
        raise PermissionDenied("You are not posted to this branch.")
    if not _has_any_at_branch(user, branch, "products.view", "inventory.view"):
        raise PermissionDenied("You do not have lookup permission at this branch.")


def _product_response(product, request, **extra):
    payload = ProductSerializer(product, context={"request": request}).data
    payload.update(extra)
    return payload


def _grn_response(grn, request, **extra):
    payload = GoodsReceivedNoteSerializer(grn, context={"request": request}).data
    payload.update(extra)
    return payload


class LookupView(APIView):
    """Preview an existing product or prefill a new-product registration."""

    # Inventory-only staff use the same lookup for price/stock checks. The
    # branch-aware check below replaces a single static permission here.
    required_permissions = ()

    def post(self, request):
        _require_any(request.user, "products.view", "inventory.view")
        serializer = LookupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        organization = _organization(request)
        branch = _branch(organization, data.get("branch"))
        _assert_lookup_access(request.user, branch)
        matches = local_product_matches(
            organization, data["barcode"], data.get("barcode_format", "")
        )
        if len(matches) > 1:
            return Response(
                {"detail": ("Multiple products match this barcode; resolve the duplicate first.")},
                status=status.HTTP_409_CONFLICT,
            )
        if matches:
            # Unknown-code metadata is not branch stock data; an existing
            # product preview is, so branch-posted users must name their branch.
            _assert_lookup_access(request.user, branch, require_branch=True)
            product = matches[0]
            can_see_purchasing = _has_any_at_branch(
                request.user, branch, "purchases.view", "inventory.view"
            )
            preview = product_preview(product, branch=branch, include_cost=can_see_purchasing)
            context = (
                receiving_context(product, organization=organization, branch=branch)
                if can_see_purchasing
                else {"pending_receipts": [], "recent_receipts": [], "open_purchase_orders": []}
            )
            return Response(
                {
                    "status": "existing",
                    "product": preview,
                    "receiving": context,
                    "stock_changed": False,
                    "confirmation_required": True,
                    "warnings": [],
                }
            )
        result = lookup_metadata(
            organization,
            data["barcode"],
            barcode_format=data.get("barcode_format", ""),
        )
        metadata = clean_metadata(result.get("metadata") or {})
        # These values are intentionally null, not provider-derived defaults.
        metadata.update({"price": None, "cost_price": None, "opening_quantity": None})
        image_path = (
            f"/api/v2/product-intel/cache/{result['cache_id']}/image/"
            if result.get("cache_id") and result.get("image_url")
            else None
        )
        if result.get("source") == "external":
            record_audit(
                action="product_intel.external_lookup",
                entity_type="product_lookup",
                entity_id=result.get("cache_id", ""),
                actor=request.user,
                request=request,
                branch=branch,
                after={
                    "source": result.get("source"),
                    "provider": result.get("provider", ""),
                    "found": result.get("found", False),
                },
            )
        return Response(
            {
                "status": "new",
                "suggestion": metadata,
                "source": result.get("source"),
                "provider": result.get("provider", ""),
                "attribution": result.get("attribution", ""),
                "source_url": result.get("source_url", ""),
                "image_path": image_path,
                "warnings": result.get("warnings", []),
                "registration_required": True,
                "stock_changed": False,
            }
        )


class RegisterView(APIView):
    required_permissions = ("products.create",)

    def post(self, request):
        serializer = ProductRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        organization = _organization(request)
        try:
            product, created = register_product(
                organization=organization, actor=request.user, data=data, request=request
            )
        except ProductAlreadyExists as exc:
            return Response(
                {
                    "detail": "This barcode is already assigned to a product.",
                    "status": "existing",
                    # Reconciliation needs identity, not a side-channel for
                    # stock or cost that products.create alone does not grant.
                    "product": {
                        "id": str(exc.product.pk),
                        "name": exc.product.name,
                        "sku": exc.product.sku,
                        "barcodes": list(
                            exc.product.barcodes.order_by("-is_primary", "barcode").values_list(
                                "barcode", flat=True
                            )
                        ),
                    },
                    "stock_changed": False,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except IntegrityError as exc:
            raise ValidationError(
                {"detail": "The barcode or SKU is already in use; retry with a new value."}
            ) from exc
        return Response(
            _product_response(
                product,
                request,
                status="registered" if created else "existing",
                warnings=registration_warnings(data),
                stock_changed=bool(created and data.get("opening_quantity")),
                idempotent=not created,
            ),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class SettingsView(APIView):
    required_permissions = ("products.view",)

    def get(self, request):
        settings = settings_for(_organization(request))
        return Response(
            {
                "external_lookup_enabled": settings.external_lookup_enabled,
                "shared_catalog_opt_in": settings.shared_catalog_opt_in,
                "ai_recognition_enabled": settings.ai_recognition_enabled,
            }
        )

    def patch(self, request):
        if not getattr(request.user, "is_superuser", False) and not user_has_permission(
            request.user, "settings.manage"
        ):
            raise PermissionDenied(
                "Changing product intelligence settings requires settings.manage."
            )
        serializer = ProductIntelligenceSettingsSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        settings = settings_for(_organization(request))
        for key, value in serializer.validated_data.items():
            setattr(settings, key, value)
        settings.updated_by = request.user
        settings.save(update_fields=[*serializer.validated_data.keys(), "updated_by", "updated_at"])
        record_audit(
            action="product_intel.settings_updated",
            entity_type="product_intelligence_settings",
            entity_id=settings.pk,
            actor=request.user,
            request=request,
            after=serializer.validated_data,
        )
        return Response(serializer.validated_data)


class SharedCatalogSubmitView(APIView):
    required_permissions = ("products.create",)

    def post(self, request):
        organization = _organization(request)
        if not settings_for(organization).shared_catalog_opt_in:
            raise PermissionDenied(
                "Shared catalogue submission is opt-in and is disabled for this organization."
            )
        serializer = SharedCatalogSubmissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        metadata = data["metadata"]
        key = normalize_barcode(data["barcode"], barcode_format=data.get("barcode_format", ""))
        candidates = barcode_candidates(
            data["barcode"], barcode_format=data.get("barcode_format", "")
        )
        try:
            with transaction.atomic():
                # Lock the canonical/equivalent rows before rechecking status.
                # Moderation takes the same lock, so a tenant cannot overwrite
                # an approval that raced with its submission.
                entries = list(
                    SharedCatalogEntry.objects.select_for_update()
                    .filter(barcode__in=candidates)
                    .order_by("barcode")[:20]
                )
                if len(entries) > 1:
                    return Response(
                        {"detail": "Equivalent shared barcode rows need platform resolution."},
                        status=status.HTTP_409_CONFLICT,
                    )
                entry = entries[0] if entries else None
                if entry is not None and entry.status == SharedCatalogEntry.Status.APPROVED:
                    return Response(
                        {"detail": "This barcode already has an approved shared entry."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if (
                    entry is not None
                    and entry.status == SharedCatalogEntry.Status.PENDING
                    and entry.submitted_organization_id != organization.pk
                ):
                    return Response(
                        {"detail": "This barcode is already awaiting moderation."},
                        status=status.HTTP_409_CONFLICT,
                    )
                values = {
                    "barcode": key,
                    "name": data["name"].strip(),
                    "brand": metadata.get("brand", ""),
                    "category": metadata.get("category", ""),
                    "pack_size": metadata.get("pack_size", ""),
                    "image_url": metadata.get("image_url", ""),
                    "source_url": metadata.get("source_url", ""),
                    "attribution": metadata.get("attribution", "ZenPOS contributors"),
                    "status": SharedCatalogEntry.Status.PENDING,
                    "submitted_by": request.user,
                    "submitted_organization": organization,
                    "moderated_by": None,
                    "moderated_at": None,
                }
                if entry is None:
                    entry = SharedCatalogEntry.objects.create(**values)
                    created = True
                else:
                    for key_name, value in values.items():
                        setattr(entry, key_name, value)
                    entry.save(update_fields=[*values.keys(), "updated_at"])
                    created = False
                record_audit(
                    action="shared_catalog.submitted",
                    entity_type="shared_catalog_entry",
                    entity_id=entry.pk,
                    actor=request.user,
                    request=request,
                    after={"barcode": entry.barcode, "status": entry.status},
                )
                return Response(
                    {"id": str(entry.pk), "status": entry.status, "barcode": entry.barcode},
                    status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
                )
        except IntegrityError:
            # Another creator won the canonical-barcode unique race. Never
            # expose a 500 or overwrite the winner's moderation state.
            return Response(
                {"detail": "This barcode was submitted concurrently; refresh and retry."},
                status=status.HTTP_409_CONFLICT,
            )



class SharedCatalogModerationView(APIView):
    """Platform-only moderation; tenant administrators cannot approve globally."""

    required_permissions = ()

    def _assert_platform(self, request):
        if not getattr(request.user, "is_superuser", False):
            raise PermissionDenied("Shared catalogue moderation is restricted to platform staff.")

    def get(self, request):
        self._assert_platform(request)
        status_value = request.query_params.get("status", "PENDING").upper()
        entries = SharedCatalogEntry.objects.filter(status=status_value)[:100]
        return Response(
            [
                {
                    "id": str(entry.pk),
                    "barcode": entry.barcode,
                    "name": entry.name,
                    "brand": entry.brand,
                    "category": entry.category,
                    "pack_size": entry.pack_size,
                    "status": entry.status,
                    "attribution": entry.attribution,
                    "submitted_organization": str(entry.submitted_organization_id)
                    if entry.submitted_organization_id
                    else None,
                }
                for entry in entries
            ]
        )

    def patch(self, request, pk):
        self._assert_platform(request)
        serializer = SharedCatalogModerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            entry = SharedCatalogEntry.objects.select_for_update().filter(pk=pk).first()
            if entry is None:
                raise ValidationError({"detail": "Shared catalogue entry not found."})
            entry.status = serializer.validated_data["status"]
            entry.moderated_by = request.user
            entry.moderated_at = timezone.now()
            entry.save(update_fields=["status", "moderated_by", "moderated_at", "updated_at"])
            record_audit(
                action="shared_catalog.moderated",
                entity_type="shared_catalog_entry",
                entity_id=entry.pk,
                actor=request.user,
                request=request,
                after={"status": entry.status, "barcode": entry.barcode},
            )
            return Response({"id": str(entry.pk), "status": entry.status})


class BatchView(APIView):
    required_permissions = ("products.create",)

    def get(self, request):
        organization = _organization(request)
        batches = RegistrationBatch.objects.filter(
            organization=organization, created_by=request.user
        )
        client_key = request.query_params.get("client_key")
        if client_key:
            batches = batches.filter(client_key=client_key)
        return Response([batch_payload(batch) for batch in batches[:20]])

    def post(self, request):
        serializer = RegistrationBatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        organization = _organization(request)
        branch = _branch(organization, data.get("branch"))
        assert_branch_access(request.user, branch, "products.create")
        batch, created = get_or_create_batch(
            organization=organization,
            actor=request.user,
            client_key=data["client_key"],
            branch=branch,
            notes=data.get("notes", ""),
        )
        return Response(
            batch_payload(batch), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )


class BatchDetailView(APIView):
    required_permissions = ("products.create",)

    def _get(self, request, pk):
        batch = (
            RegistrationBatch.objects.filter(
                pk=pk, organization=_organization(request), created_by=request.user
            )
            .select_related("branch", "organization")
            .first()
        )
        if batch is None:
            raise ValidationError({"detail": "Registration draft not found."})
        assert_branch_access(request.user, batch.branch, "products.create")
        return batch

    def get(self, request, pk):
        return Response(batch_payload(self._get(request, pk)))


class BatchItemView(BatchDetailView):
    def post(self, request, pk):
        batch = self._get(request, pk)
        serializer = RegistrationBatchItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        item, created = upsert_batch_item(
            batch=batch,
            actor=request.user,
            client_item_id=data["client_item_id"],
            barcode=data["barcode"],
            payload=data["payload"],
        )
        payload = batch_payload(batch)
        row = next(row for row in payload["items"] if row["id"] == str(item.pk))
        return Response(row, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class BatchConfirmView(BatchDetailView):
    def post(self, request, pk):
        batch = self._get(request, pk)
        batch, created = confirm_batch(batch=batch, actor=request.user, request=request)
        payload = batch_payload(batch)
        payload["idempotent"] = not created
        return Response(payload)


class ReceivingScanView(APIView):
    required_permissions = ()

    def post(self, request):
        _require_any(request.user, "purchases.create", "purchases.receive")
        serializer = ReceivingScanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = _organization(request)
        try:
            grn, created = scan_to_receipt(
                organization=organization,
                actor=request.user,
                data=serializer.validated_data,
                request=request,
            )
        except ProductNotFoundForReceipt:
            suggestion = lookup_metadata(
                organization,
                serializer.validated_data["barcode"],
                barcode_format=serializer.validated_data.get("barcode_format", ""),
            )
            return Response(
                {
                    "detail": "Register this product before receiving it.",
                    "status": "new_product_required",
                    "suggestion": clean_metadata(suggestion.get("metadata") or {}),
                    "warnings": suggestion.get("warnings", []),
                    "stock_changed": False,
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        scan_record = (
            ReceiptScanRecord.objects.filter(
                organization=organization,
                client_key=serializer.validated_data["client_key"],
            )
            .select_related("line__product")
            .first()
        )
        return Response(
            _grn_response(
                grn,
                request,
                stock_changed=False,
                scanned_product=(
                    str(scan_record.line.product_id)
                    if scan_record is not None and scan_record.line_id
                    else None
                ),
                scanned_line=(
                    str(scan_record.line_id)
                    if scan_record is not None and scan_record.line_id
                    else None
                ),
            ),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ReceivingConfirmView(APIView):
    required_permissions = ()

    def post(self, request):
        _require_any(request.user, "purchases.receive")
        serializer = ReceivingConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = _organization(request)
        try:
            grn, created = confirm_receipt(
                organization=organization,
                actor=request.user,
                grn_id=serializer.validated_data["grn"],
                client_key=serializer.validated_data.get("client_key"),
                request=request,
            )
        except GRNPostError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(_grn_response(grn, request, stock_changed=created, idempotent=not created))


class CachedImageView(APIView):
    required_permissions = ("products.view",)

    def get(self, request, pk):
        return cached_image_response(cache_id=pk, organization=_organization(request))


class AIRecognitionView(APIView):
    required_permissions = ("products.create",)

    def post(self, request):
        organization = _organization(request)
        settings = settings_for(organization)
        image = request.FILES.get("image")
        if image is None:
            raise ValidationError({"image": "Choose a product image."})
        try:
            result = recognize_image(image=image, enabled=settings.ai_recognition_enabled)
        except RecognitionDisabled as exc:
            return Response(
                {
                    "detail": str(exc),
                    "feature_disabled": True,
                    "manual_registration_available": True,
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        record_audit(
            action="product_intel.ai_recognition",
            entity_type="product_recognition",
            entity_id=result["image_sha256"],
            actor=request.user,
            request=request,
            after={"suggestions": len(result["suggestions"]), "requires_confirmation": True},
        )
        return Response(result)
