"""Bounded, create-only CSV catalogue imports and spreadsheet-safe exports."""

import csv
import json
from io import StringIO

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from modules.core.audit import record_audit
from modules.organizations.models import Organization

from .models import Product, ProductBarcode, Unit
from .serializers import ProductSerializer

COLUMNS = (
    "name",
    "sku",
    "barcode",
    "price",
    "cost_price",
    "unit_abbreviation",
    "low_stock_threshold",
    "track_inventory",
    "is_active",
    "sale_by_weight",
    "weighted_barcode_code",
    "product_type",
    "specifications",
    "pages",
    "size",
    "variant",
    "pack_size",
)
REQUIRED_COLUMNS = {"name", "barcode", "price", "cost_price"}
HEADER_ALIASES = {
    "product name": "name",
    "item name": "name",
    "primary barcode": "barcode",
    "selling price": "price",
    "retail price": "price",
    "cost price": "cost_price",
    "product type": "product_type",
    "number of pages": "pages",
    "pack size": "pack_size",
    "unit abbreviation": "unit_abbreviation",
    "low stock alert": "low_stock_threshold",
}
MAX_ROWS = 500
MAX_CSV_CHARS = 500_000


class ImportRequestSerializer(serializers.Serializer):
    csv = serializers.CharField(max_length=MAX_CSV_CHARS, trim_whitespace=False)
    dry_run = serializers.BooleanField(default=True)


def parse_csv(source):
    """Reject malformed headers, unknown columns, and unbounded files."""
    if "\x00" in source:
        raise ValidationError({"csv": "Null characters are not supported."})
    try:
        reader = csv.DictReader(StringIO(source.lstrip("\ufeff"), newline=""), strict=True)
        headers = [
            HEADER_ALIASES.get(header.strip().lower(), header.strip().lower())
            for header in (reader.fieldnames or [])
        ]
        reader.fieldnames = headers
        if (
            not REQUIRED_COLUMNS.issubset(headers)
            or len(headers) != len(set(headers))
            or set(headers) - set(COLUMNS)
        ):
            raise ValidationError(
                {"csv": "Template headers required: name, barcode, price and cost_price."}
            )
        rows = []
        for number, row in enumerate(reader, start=2):
            if len(rows) == MAX_ROWS:
                raise ValidationError({"csv": f"Import at most {MAX_ROWS} products at a time."})
            if None in row or any(value is None for value in row.values()):
                raise ValidationError({"csv": f"Row {number} has the wrong number of columns."})
            rows.append((number, {key: value.strip() for key, value in row.items()}))
    except csv.Error as exc:
        raise ValidationError({"csv": "Malformed CSV. Check quoting and field lengths."}) from exc
    if not rows:
        raise ValidationError({"csv": "No product rows found."})
    return rows


def validate_rows(rows, organization, request):
    barcodes = set(
        ProductBarcode.objects.filter(
            organization=organization, barcode__in=[row["barcode"] for _, row in rows]
        ).values_list("barcode", flat=True)
    )
    units = dict(Unit.objects.filter(organization=organization).values_list("abbreviation", "pk"))
    errors = []
    valid = []
    seen = set()
    seen_skus = set()
    for number, row in rows:
        extra_columns = {
            "unit_abbreviation",
            "specifications",
            "pages",
            "size",
            "variant",
            "pack_size",
        }
        data = {key: value for key, value in row.items() if key not in extra_columns}
        problems = {}
        sku = row.get("sku", "").casefold()
        if sku:
            if sku in seen_skus:
                problems["sku"] = ["Duplicate SKU in this CSV."]
            seen_skus.add(sku)
        specs = {}
        if row.get("specifications"):
            try:
                specs = json.loads(row["specifications"])
                if not isinstance(specs, dict):
                    raise ValueError
            except ValueError:
                problems["specifications"] = [
                    "Use a JSON object of specification names and text values."
                ]
                specs = {}
        for column, label in (
            ("pages", "Pages"),
            ("size", "Size"),
            ("variant", "Variant"),
            ("pack_size", "Pack size"),
        ):
            if row.get(column):
                if label in specs and specs[label] != row[column]:
                    problems[column] = ["Conflicts with the specifications column."]
                else:
                    specs[label] = row[column]
        data["specifications"] = specs
        for key in ("low_stock_threshold", "track_inventory", "is_active", "sale_by_weight"):
            if not data.get(key):
                data.pop(key, None)
        barcode = row["barcode"]
        if not barcode:
            problems["barcode"] = ["A unique primary barcode is required for bulk creation."]
        elif barcode in barcodes or barcode in seen:
            problems["barcode"] = ["Barcode already exists in this catalogue or CSV."]
        seen.add(barcode)
        unit = row.get("unit_abbreviation")
        if unit:
            if unit not in units:
                problems["unit_abbreviation"] = ["Create this stock unit before importing."]
            else:
                data["unit"] = units[unit]
        serializer = ProductSerializer(data=data, context={"request": request})
        if not serializer.is_valid():
            problems.update(serializer.errors)
        elif serializer.validated_data["cost_price"] < 0:
            problems["cost_price"] = ["Cost price must be non-negative."]
        if problems:
            errors.append({"row": number, "errors": problems})
        else:
            valid.append(serializer)
    return valid, errors


def import_catalogue(source, *, organization, request, dry_run):
    rows = parse_csv(source)
    if dry_run:
        valid, errors = validate_rows(rows, organization, request)
        return {"dry_run": True, "valid": len(valid), "created": 0, "errors": errors}

    try:
        with transaction.atomic():
            # Serialize concurrent batch imports for this organization, then
            # validate again. Unique barcode constraints protect concurrent
            # ordinary product creates too. Never partially import a file.
            Organization.objects.select_for_update().get(pk=organization.pk)
            valid, errors = validate_rows(rows, organization, request)
            if errors:
                return {"dry_run": False, "valid": len(valid), "created": 0, "errors": errors}
            # Reserve explicit legacy codes first, so automatic allocation cannot
            # take a code supplied by a later CSV row.
            for serializer in sorted(valid, key=lambda item: not item.validated_data.get("sku")):
                serializer.save(organization=organization)
            record_audit(
                action="catalog.csv_imported",
                entity_type="organization",
                entity_id=organization.pk,
                request=request,
                actor=request.user,
                after={"created": len(valid)},
            )
    except IntegrityError as exc:
        raise ValidationError(
            {"csv": "A conflicting catalogue change occurred. No rows imported; validate again."}
        ) from exc
    return {"dry_run": False, "valid": len(valid), "created": len(valid), "errors": []}


def safe_cell(value):
    """Prevent formula execution when CSV is opened in spreadsheet software."""
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def export_rows(organization):
    """Stream the active (not archived) organization catalogue, not stock totals."""

    class Echo:
        def write(self, value):
            return value

    writer = csv.writer(Echo())
    yield writer.writerow(COLUMNS)
    products = (
        Product.objects.filter(organization=organization)
        .select_related("unit")
        .prefetch_related("barcodes")
        .order_by("name", "pk")
    )
    for product in products.iterator(chunk_size=200):
        primary = next((code.barcode for code in product.barcodes.all() if code.is_primary), "")
        yield writer.writerow(
            [
                safe_cell(product.name),
                safe_cell(product.sku),
                safe_cell(primary),
                str(product.price),
                str(product.cost_price),
                safe_cell(product.unit.abbreviation if product.unit_id else ""),
                product.low_stock_threshold,
                str(product.track_inventory).lower(),
                str(product.is_active).lower(),
                str(product.sale_by_weight).lower(),
                safe_cell(product.weighted_barcode_code),
                safe_cell(product.product_type),
                safe_cell(json.dumps(product.specifications, ensure_ascii=False)),
                "",
                "",
                "",
                "",
            ]
        )
