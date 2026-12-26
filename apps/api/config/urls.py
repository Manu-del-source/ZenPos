from django.contrib import admin
from django.urls import include, path

from modules.payments.views import mpesa_c2b_confirmation, mpesa_c2b_validation

from . import views

# Each module owns its own router and urlconf. They are mounted under a shared
# prefix rather than each declaring its own, so the API surface stays in one
# readable place. ModuleRouter disables the per-router API root view, which
# would otherwise be registered once per module under the same URL name.
api_v2_patterns = [
    path("", include("modules.accounts.urls")),
    path("", include("modules.branches.urls")),
    path("", include("modules.expenses.urls")),
    path("", include("modules.catalog.urls")),
    path("", include("modules.scanner.urls")),
    path("", include("modules.customers.urls")),
    path("", include("modules.inventory.urls")),
    path("", include("modules.purchasing.urls")),
    path("", include("modules.product_intel.urls")),
    path("", include("modules.organizations.urls")),
    path("", include("modules.payments.urls")),
    path("", include("modules.loyalty.urls")),
    path("", include("modules.reporting.urls")),
    path("", include("modules.etims.urls")),
    path("", include("modules.sales.urls")),
]

urlpatterns = [
    path("", views.landing_page, name="landing"),
    path("healthz/", views.health_check, name="healthz"),
    path("admin/", admin.site.urls),
    path("api/v2/", include(api_v2_patterns)),
    # Provider callbacks live outside /api/v2/: they are anonymous, verified
    # by a secret path segment rather than a permission, and Safaricom is
    # given the full URL. See modules/payments/views.py (ADR-0012).
    path("callbacks/", include("modules.payments.mpesa_urls")),
    path("callbacks/mpesa/c2b/<str:secret>/validation/", mpesa_c2b_validation, name="mpesa-c2b-validation"),  # noqa: E501
    path("callbacks/mpesa/c2b/<str:secret>/confirmation/", mpesa_c2b_confirmation, name="mpesa-c2b-confirmation"),  # noqa: E501
]
