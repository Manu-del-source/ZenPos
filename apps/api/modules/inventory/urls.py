from django.urls import path

from config.routing import ModuleRouter

from .views import (
    InventoryMovementViewSet,
    OpeningStockView,
    StockAdjustmentViewSet,
    StockCountViewSet,
    StockTransferViewSet,
)

router = ModuleRouter()
router.register("adjustments", StockAdjustmentViewSet, basename="adjustment")
router.register("inventory-movements", InventoryMovementViewSet, basename="inventory-movement")
router.register("stock-counts", StockCountViewSet, basename="stock-count")
router.register("transfers", StockTransferViewSet, basename="stock-transfer")

urlpatterns = [
    # A product's first stock at one branch. Kept out of the adjustment
    # endpoint so "opening a balance" and "correcting a balance" stay
    # distinguishable in the ledger and in authorization.
    path("opening-stock/", OpeningStockView.as_view(), name="opening-stock"),
    *router.urls,
]
