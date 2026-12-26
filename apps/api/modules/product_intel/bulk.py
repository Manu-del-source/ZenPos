"""Recoverable, idempotent bulk product-registration drafts."""

from __future__ import annotations

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.core.audit import record_audit
from modules.organizations.models import Organization

from .lookup import local_product_matches
from .models import RegistrationBatch, RegistrationBatchItem
from .registration import (
    ProductAlreadyExists,
    assert_branch_access,
    register_product,
    registration_warnings,
)
from .serializers import ProductRegistrationSerializer


@transaction.atomic
def get_or_create_batch(*, organization, actor, client_key, branch=None, notes=""):
    if not getattr(actor, "is_superuser", False) and actor.organization_id != organization.pk:
        raise PermissionDenied("This registration draft belongs to another organization.")
    if branch is not None and branch.organization_id != organization.pk:
        raise ValidationError({"branch": "Choose a branch from this organization."})
    assert_branch_access(actor, branch, "products.create")
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    batch = (
        RegistrationBatch.objects.filter(organization=organization, client_key=client_key)
        .select_for_update()
        .first()
    )
    if batch is not None:
        if batch.created_by_id != actor.pk and not getattr(actor, "is_superuser", False):
            raise PermissionDenied("This registration draft belongs to another user.")
        if batch.branch_id != getattr(branch, "pk", None) or batch.notes != (notes or ""):
            raise ValidationError(
                {"client_key": "This draft key was already used for different details."}
            )
        return batch, False
    batch = RegistrationBatch.objects.create(
        organization=organization,
        branch=branch,
        created_by=actor,
        client_key=client_key,
        notes=notes or "",
    )
    record_audit(
        action="product_registration_batch.created",
        entity_type="product_registration_batch",
        entity_id=batch.pk,
        actor=actor,
        branch=branch,
        after={"client_key": str(client_key)},
    )
    return batch, True


@transaction.atomic
def upsert_batch_item(*, batch, actor, client_item_id, barcode, payload):
    if not getattr(actor, "is_superuser", False) and actor.organization_id != batch.organization_id:
        raise PermissionDenied("This registration draft belongs to another organization.")
    Organization.objects.select_for_update().get(pk=batch.organization_id)
    batch = RegistrationBatch.objects.select_for_update().get(pk=batch.pk)
    assert_branch_access(actor, batch.branch, "products.create")
    if batch.status != RegistrationBatch.Status.DRAFT:
        raise ValidationError({"detail": "Confirmed registration batches cannot be edited."})
    if batch.created_by_id != actor.pk and not getattr(actor, "is_superuser", False):
        raise PermissionDenied("This registration draft belongs to another user.")
    item = (
        RegistrationBatchItem.objects.filter(batch=batch, client_item_id=client_item_id)
        .select_for_update()
        .first()
    )
    if item is not None and item.status == RegistrationBatchItem.Status.REGISTERED:
        return item, False
    duplicate = (
        RegistrationBatchItem.objects.filter(batch=batch, barcode=barcode)
        .exclude(client_item_id=client_item_id)
        .first()
    )
    if duplicate is not None:
        raise ValidationError({"barcode": "This barcode is already queued in the batch."})
    warnings = registration_warnings(payload)
    matches = local_product_matches(batch.organization, barcode, payload.get("barcode_format", ""))
    if matches:
        warnings.append(
            f"Barcode already belongs to {matches[0].name}; registration will be refused."
        )
    values = {
        "barcode": barcode,
        "payload": payload,
        "warnings": warnings,
        "status": RegistrationBatchItem.Status.PENDING,
        "error": "",
    }
    if item is None:
        item = RegistrationBatchItem.objects.create(
            batch=batch, client_item_id=client_item_id, **values
        )
        created = True
    else:
        for key, value in values.items():
            setattr(item, key, value)
        item.save(update_fields=[*values.keys(), "updated_at"])
        created = False
    return item, created


@transaction.atomic
def confirm_batch(*, batch, actor, request=None):
    if not getattr(actor, "is_superuser", False) and actor.organization_id != batch.organization_id:
        raise PermissionDenied("This registration draft belongs to another organization.")
    Organization.objects.select_for_update().get(pk=batch.organization_id)
    # Branch is nullable; lock the batch row, not its outer-joined relations.
    batch = (
        RegistrationBatch.objects.select_for_update(of=("self",))
        .select_related("branch", "organization")
        .get(pk=batch.pk)
    )
    assert_branch_access(actor, batch.branch, "products.create")
    if batch.created_by_id != actor.pk and not getattr(actor, "is_superuser", False):
        raise PermissionDenied("This registration draft belongs to another user.")
    if batch.status == RegistrationBatch.Status.CONFIRMED:
        return batch, False
    if batch.status != RegistrationBatch.Status.DRAFT:
        raise ValidationError({"detail": "This registration batch is not editable."})
    items = list(batch.items.select_for_update().order_by("created_at", "id"))
    if not items:
        raise ValidationError({"detail": "Scan at least one product before confirming."})

    # The surrounding atomic block makes this all-or-nothing. No item is marked
    # registered until its product and optional ledger movement have succeeded.
    for item in items:
        if item.status == RegistrationBatchItem.Status.REGISTERED and item.product_id:
            continue
        payload = dict(item.payload or {})
        payload["barcode"] = item.barcode
        payload["branch"] = str(batch.branch_id) if batch.branch_id else None
        payload["client_key"] = None
        serializer = ProductRegistrationSerializer(data=payload)
        if not serializer.is_valid():
            raise ValidationError({"item": str(item.client_item_id), "errors": serializer.errors})
        data = serializer.validated_data
        warnings = registration_warnings(data)
        try:
            product, _ = register_product(
                organization=batch.organization,
                actor=actor,
                data=data,
                request=request,
                branch=batch.branch,
            )
        except ProductAlreadyExists as exc:
            raise ValidationError(
                {
                    "item": str(item.client_item_id),
                    "barcode": f"Already assigned to {exc.product.name}.",
                }
            ) from exc
        item.product = product
        item.sku = product.sku
        item.status = RegistrationBatchItem.Status.REGISTERED
        item.warnings = warnings
        item.error = ""
        item.save(update_fields=["product", "sku", "status", "warnings", "error", "updated_at"])

    batch.status = RegistrationBatch.Status.CONFIRMED
    batch.save(update_fields=["status", "updated_at"])
    record_audit(
        action="product_registration_batch.confirmed",
        entity_type="product_registration_batch",
        entity_id=batch.pk,
        actor=actor,
        request=request,
        branch=batch.branch,
        after={"items": len(items), "status": batch.status},
    )
    return batch, True


def batch_payload(batch) -> dict:
    return {
        "id": str(batch.pk),
        "client_key": str(batch.client_key),
        "status": batch.status,
        "branch": str(batch.branch_id) if batch.branch_id else None,
        "notes": batch.notes,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "updated_at": batch.updated_at.isoformat() if batch.updated_at else None,
        "items": [
            {
                "id": str(item.pk),
                "client_item_id": str(item.client_item_id),
                "barcode": item.barcode,
                "payload": item.payload,
                "product": str(item.product_id) if item.product_id else None,
                "product_name": item.product.name if item.product_id else "",
                "sku": item.sku,
                "status": item.status,
                "error": item.error,
                "warnings": item.warnings,
            }
            for item in batch.items.all()
        ],
    }
