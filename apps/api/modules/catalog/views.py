from decimal import Decimal

from django.db import models, transaction
from django.db.models.functions import Coalesce
from django.http import StreamingHttpResponse
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from modules.accounts.permissions import (
    branch_access_error,
    branch_permission_error,
    user_has_permission,
    user_has_permission_at_branch,
    user_may_operate_at_branch,
)
from modules.accounts.stations import restaurant, station
from modules.branches.models import Branch
from modules.core.mixins import OrganizationScopedMixin
from modules.inventory.models import BranchStock, KitchenStock
from modules.inventory.services import available_for_sale
from modules.organizations.models import Organization

from .bulk import ImportRequestSerializer, export_rows, import_catalogue
from .models import (
    Brand,
    Category,
    PriceHistory,
    Product,
    ProductBarcode,
    TaxRate,
    Unit,
    WeightedBarcodeFormat,
)
from .serializers import (
    BrandSerializer,
    CategorySerializer,
    PriceHistorySerializer,
    ProductBarcodeSerializer,
    ProductSerializer,
    TaxRateSerializer,
    UnitSerializer,
    WeightedBarcodeFormatSerializer,
)

# Reading the catalogue needs products.view; adding to it needs products.create;
# changing it - including a price, which is recorded in price_history - needs
# products.update. Categories, brands, units and tax rates are catalogue masters
# and share these codes rather than carrying a set of their own: they are rows a
# product points at, not separately privileged objects.
CATALOGUE_VIEW = ("products.view",)
CATALOGUE_WRITE_PERMISSIONS = {
    "create": ("products.create",),
    "update": ("products.update",),
    "partial_update": ("products.update",),
    "destroy": ("products.update",),
}


class ProductViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = {
        **CATALOGUE_WRITE_PERMISSIONS,
        # Search checks either scan or catalogue permission, then the specific branch.
        "search": (),
        "import_csv": ("products.view", "products.create"),
        "export_csv": ("products.view", "products.update"),
        "low_stock": ("products.view", "inventory.view"),
    }

    def _catalogue_batch_organization(self, request, permissions):
        organization = self.get_organization()
        if organization is None or not all(
            user_has_permission_at_branch(request.user, code, None) for code in permissions
        ):
            raise PermissionDenied("Organization-wide catalogue permissions are required.")
        return organization

    @action(detail=False, methods=["post"], url_path="import-csv")
    def import_csv(self, request):
        organization = self._catalogue_batch_organization(
            request, ("products.view", "products.create")
        )
        serializer = ImportRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = import_catalogue(
            serializer.validated_data["csv"],
            organization=organization,
            request=request,
            dry_run=serializer.validated_data["dry_run"],
        )
        return Response(
            result,
            status=status.HTTP_400_BAD_REQUEST if result["errors"] else status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="export-csv")
    def export_csv(self, request):
        organization = self._catalogue_batch_organization(
            request, ("products.view", "products.update")
        )
        response = StreamingHttpResponse(export_rows(organization), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="zenpos-catalogue.csv"'
        response["Cache-Control"] = "private, no-store"
        return response

    @action(detail=False, methods=["get"], url_path="low-stock")
    def low_stock(self, request):
        organization = self.get_organization()
        if organization is None:
            raise PermissionDenied("An organization is required.")
        branch_id = serializers.UUIDField().run_validation(request.query_params.get("branch"))
        branch = get_object_or_404(Branch, pk=branch_id, organization=organization, is_active=True)
        allowed = set(request.user.branch_access.values_list("branch_id", flat=True))
        if not request.user.is_superuser and allowed and branch.pk not in allowed:
            raise PermissionDenied("You are not posted to this branch.")
        for code in ("products.view", "inventory.view"):
            if not user_has_permission_at_branch(request.user, code, branch.pk):
                raise PermissionDenied(f"Permission {code} is required at this branch.")

        balance = BranchStock.objects.filter(
            branch=branch, organization=organization, product_id=models.OuterRef("pk")
        )
        quantity_field = models.DecimalField(max_digits=12, decimal_places=3)
        products = (
            Product.objects.filter(organization=organization, is_active=True, track_inventory=True)
            .select_related("unit")
            .annotate(
                branch_quantity=Coalesce(
                    models.Subquery(balance.values("quantity")[:1]),
                    models.Value(Decimal("0")),
                    output_field=quantity_field,
                ),
                has_branch_balance=models.Exists(balance),
            )
            .filter(branch_quantity__lte=models.F("low_stock_threshold"))
            .order_by("branch_quantity", "name", "pk")
        )
        search = request.query_params.get("search", "").strip()
        if search:
            products = products.filter(
                models.Q(name__icontains=search)
                | models.Q(sku__icontains=search)
                | models.Q(barcodes__barcode=search)
            ).distinct()
        page = self.paginate_queryset(products)
        rows = [
            {
                "id": str(product.pk),
                "name": product.name,
                "sku": product.sku,
                "price": str(product.price),
                "branch_quantity": str(product.branch_quantity),
                "has_branch_balance": product.has_branch_balance,
                "low_stock_threshold": product.low_stock_threshold,
                "unit_abbreviation": product.unit.abbreviation if product.unit_id else "",
            }
            for product in page
        ]
        return self.get_paginated_response(rows)

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .select_related("category", "brand", "unit", "tax_rate")
            .prefetch_related("barcodes")
        )

        search = self.request.query_params.get("search")
        if search:
            queryset = queryset.filter(
                models.Q(name__icontains=search)
                | models.Q(sku__icontains=search)
                | models.Q(barcodes__barcode=search)
            ).distinct()

        return queryset

    def _lock_product(self, instance, changes):
        product = get_object_or_404(Product.objects.select_for_update(), pk=instance.pk)
        if (
            not changes.get("track_inventory", product.track_inventory)
            or not changes.get("is_active", product.is_active)
            or ("unit" in changes and getattr(changes["unit"], "pk", None) != product.unit_id)
        ) and KitchenStock.objects.filter(stock__product=product, quantity__gt=0).exists():
            raise serializers.ValidationError(
                {"detail": "Return kitchen stock to the store before changing this product."}
            )
        return product

    def perform_create(self, serializer):
        """Authorize opening stock before the product row is written.

        Catalogue permissions decide *what* may be added; the branch named for
        opening stock decides *where*. An Inventory Manager who may adjust one
        shop's stock can therefore register a product and open its balance
        there, without an organization-wide ``inventory.adjust`` grant.
        """
        branch = serializer.validated_data.get("opening_stock_branch")
        if serializer.validated_data.get("opening_stock") is not None and branch is not None:
            user = self.request.user
            if not user_may_operate_at_branch(user, branch.pk):
                raise PermissionDenied(branch_access_error(branch))
            if not user_has_permission_at_branch(user, "inventory.adjust", branch.pk):
                raise PermissionDenied(branch_permission_error("inventory.adjust", branch))
        super().perform_create(serializer)

    @transaction.atomic
    def perform_update(self, serializer):
        if "sku" in serializer.validated_data:
            Organization.objects.select_for_update().get(pk=serializer.instance.organization_id)
        serializer.instance = self._lock_product(serializer.instance, serializer.validated_data)
        super().perform_update(serializer)

    @transaction.atomic
    def perform_destroy(self, instance):
        """Archive the product instead of deleting it.

        Two reasons this is not ``instance.delete()``: a product that has ever
        been sold is referenced by ``SaleItem`` with ``on_delete=PROTECT``, so a
        hard delete raises ``ProtectedError`` and used to answer HTTP 500; and
        deleting the row would erase the name a historical receipt prints. The
        row is archived (``SoftDeleteModel``), which hides it from the catalogue
        and keeps every past sale explainable.
        """
        self._lock_product(instance, {"is_active": False}).soft_delete()

    def _barcode_queryset(self):
        """Barcodes the caller may resolve, scoped the same way products are."""
        queryset = ProductBarcode.objects.select_related("product")

        if getattr(self.request.user, "is_superuser", False):
            return queryset

        organization = self.get_organization()
        if organization is None:
            return queryset.none()

        return queryset.filter(organization=organization)

    def _scan_access(self):
        """Check station and branch before resolving even an unknown barcode."""
        user = self.request.user
        branch_id = self.request.query_params.get("branch")
        assigned = station(user)
        if assigned:
            if restaurant(assigned) or (branch_id and str(assigned.branch_id) != branch_id):
                raise PermissionDenied("Use the barcode register at your assigned branch.")
            branch_id = assigned.branch_id
        if not branch_id and not user_has_permission_at_branch(user, "products.view", None):
            branch_id = (
                user.branch_access.filter(is_default=True)
                .values_list("branch_id", flat=True)
                .first()
            )
            if not branch_id:
                raise PermissionDenied("Select a branch to scan a barcode.")

        branch = None
        if branch_id:
            branches = Branch.objects.filter(is_active=True)
            if not user.is_superuser:
                branches = branches.filter(organization=self.get_organization())
            branch = get_object_or_404(branches, pk=branch_id)
            allowed = set(user.branch_access.values_list("branch_id", flat=True))
            if not user.is_superuser and allowed and branch.pk not in allowed:
                raise PermissionDenied("You are not posted to this branch.")
        scope = branch.pk if branch else None
        browse = user_has_permission_at_branch(user, "products.view", scope)
        if not browse and not user_has_permission_at_branch(user, "products.scan", scope):
            raise PermissionDenied("You cannot scan products at this branch.")
        return branch, browse

    def _scan_response(self, product, branch, browse, quantity=None):
        if branch and branch.organization_id != product.organization_id:
            raise NotFound("Product not found.")
        data = ProductSerializer(product).data
        if not browse:
            # Allowlist the fields needed for the cart. Keep costs, reorder levels,
            # other labels and organization-wide inventory out of the scan response.
            fields = (
                "id",
                "name",
                "sku",
                "price",
                "is_active",
                "track_inventory",
                "unit_abbreviation",
                "unit_allows_fraction",
                "tax_rate_name",
                "tax_rate_rate",
                "tax_rate_is_inclusive",
                "sale_by_weight",
            )
            data = {field: data[field] for field in fields if field in data}
        if quantity is not None:
            data["scan_quantity"] = format(quantity, "f")
        if product.track_inventory:
            data["stock_level"] = str(available_for_sale(product, branch))
        return Response(data)

    @action(detail=False, methods=["get"])
    def search(self, request):
        """Resolve a scanned barcode to a single product."""
        if not any(
            user_has_permission(request.user, code) for code in ("products.scan", "products.view")
        ):
            raise PermissionDenied("Barcode lookup is not permitted.")
        barcode = request.query_params.get("barcode", "").strip()
        if barcode:
            branch, browse = self._scan_access()
            match = (
                self._barcode_queryset()
                .filter(barcode=barcode, product__is_active=True, product__deleted_at__isnull=True)
                .first()
            )
            if match:
                return self._scan_response(match.product, branch, browse)

            organization = self.get_organization()
            fmt = (
                WeightedBarcodeFormat.objects.filter(
                    organization=organization, is_active=True
                ).first()
                if organization
                else None
            )
            if fmt and (len(barcode) != fmt.barcode_length or not barcode.isdigit()):
                fmt = None
            if fmt and fmt.prefix and not barcode.startswith(fmt.prefix):
                fmt = None
            if fmt and fmt.verify_ean13_check_digit:
                if len(barcode) != 13:
                    fmt = None
                else:
                    body = [int(digit) for digit in barcode[:12]]
                    expected = (10 - (sum(body[::2]) + 3 * sum(body[1::2])) % 10) % 10
                    if expected != int(barcode[-1]):
                        fmt = None
            if fmt:
                start = fmt.product_code_start
                code = barcode[start : start + fmt.product_code_length]
                qstart = fmt.quantity_start
                raw_quantity = barcode[qstart : qstart + fmt.quantity_length]
                if (
                    len(code) == fmt.product_code_length
                    and len(raw_quantity) == fmt.quantity_length
                ):
                    product = (
                        Product.objects.filter(
                            organization=organization,
                            weighted_barcode_code=code,
                            sale_by_weight=True,
                            is_active=True,
                            deleted_at__isnull=True,
                            unit__allows_fraction=True,
                        )
                        .select_related("unit", "tax_rate")
                        .first()
                    )
                    if product:
                        quantity = Decimal(raw_quantity) / (
                            Decimal(10) ** fmt.quantity_decimal_places
                        )
                        if quantity > 0:
                            quantity = quantity.quantize(
                                Decimal(1).scaleb(-fmt.quantity_decimal_places)
                            )
                            return self._scan_response(product, branch, browse, quantity)

        return Response(
            {"detail": "Product not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    @action(detail=False, methods=["get", "put"], url_path="weighted-barcode-format")
    def weighted_barcode_format(self, request):
        """Read or configure the single organization-scoped scale label format."""
        organization = self.get_organization()
        if organization is None:
            raise PermissionDenied("An organization is required.")
        if request.method == "PUT":
            if not user_has_permission_at_branch(request.user, "products.update", None):
                raise PermissionDenied("Organization-wide catalogue permissions are required.")
            current = WeightedBarcodeFormat.objects.filter(organization=organization).first()
            serializer = WeightedBarcodeFormatSerializer(
                current, data=request.data, partial=current is not None
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save(organization=organization)
            return Response(WeightedBarcodeFormatSerializer(instance).data)
        if not user_has_permission_at_branch(request.user, "products.view", None):
            raise PermissionDenied("Organization-wide catalogue permissions are required.")
        instance = WeightedBarcodeFormat.objects.filter(organization=organization).first()
        return Response(WeightedBarcodeFormatSerializer(instance).data if instance else None)


class CategoryViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = Category.objects.select_related("parent").all()
    serializer_class = CategorySerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = CATALOGUE_WRITE_PERMISSIONS


class BrandViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = Brand.objects.all()
    serializer_class = BrandSerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = CATALOGUE_WRITE_PERMISSIONS


class UnitViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = Unit.objects.all()
    serializer_class = UnitSerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = CATALOGUE_WRITE_PERMISSIONS


class TaxRateViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = TaxRate.objects.all()
    serializer_class = TaxRateSerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = CATALOGUE_WRITE_PERMISSIONS


class ProductBarcodeViewSet(OrganizationScopedMixin, viewsets.ModelViewSet):
    queryset = ProductBarcode.objects.select_related("product").all()
    serializer_class = ProductBarcodeSerializer

    required_permissions = CATALOGUE_VIEW
    required_permissions_by_action = CATALOGUE_WRITE_PERMISSIONS


class PriceHistoryViewSet(OrganizationScopedMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only: rows are written by the product serializer, not by clients."""

    queryset = PriceHistory.objects.select_related("product", "changed_by").all()
    serializer_class = PriceHistorySerializer
    organization_field = "product__organization"

    required_permissions = CATALOGUE_VIEW
