from config.routing import ModuleRouter

from .views import RestaurantOrderViewSet, SaleReturnViewSet, SaleViewSet

router = ModuleRouter()
router.register("sales", SaleViewSet, basename="sale")
router.register("returns", SaleReturnViewSet, basename="sale-return")
router.register("restaurant-orders", RestaurantOrderViewSet, basename="restaurant-order")

urlpatterns = router.urls
