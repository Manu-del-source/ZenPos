from django.urls import path

from config.routing import ModuleRouter

from .views import (
    BusinessUnitViewSet,
    OrganizationViewSet,
    PlatformOrganizationViewSet,
)

router = ModuleRouter()
router.register("organizations", OrganizationViewSet, basename="organization")
router.register("business-units", BusinessUnitViewSet, basename="business-unit")

urlpatterns = [
    *router.urls,
    # Platform-operator surface: opening and closing tenants.
    path(
        "platform/organizations/",
        PlatformOrganizationViewSet.as_view({"post": "create"}),
        name="platform-organization-create",
    ),
    path(
        "platform/organizations/<uuid:pk>/suspend/",
        PlatformOrganizationViewSet.as_view({"post": "suspend"}),
        name="platform-organization-suspend",
    ),
    path(
        "platform/organizations/<uuid:pk>/activate/",
        PlatformOrganizationViewSet.as_view({"post": "activate"}),
        name="platform-organization-activate",
    ),
]
