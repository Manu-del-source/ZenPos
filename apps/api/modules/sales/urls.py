from config.routing import ModuleRouter

from .restaurant_setup import RestaurantMenuEntryViewSet, RestaurantTableViewSet
from .views import RestaurantOrderViewSet, SaleReturnViewSet, SaleViewSet

router = ModuleRouter()
router.register("sales", SaleViewSet, basename="sale")
router.register("returns", SaleReturnViewSet, basename="sale-return")
router.register("restaurant-orders", RestaurantOrderViewSet, basename="restaurant-order")

router.register("restaurant-tables", RestaurantTableViewSet, basename="restaurant-table")
router.register("restaurant-menu", RestaurantMenuEntryViewSet, basename="restaurant-menu")

urlpatterns = router.urls
