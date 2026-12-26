from django.urls import path

from .views import (
    AIRecognitionView,
    BatchConfirmView,
    BatchDetailView,
    BatchItemView,
    BatchView,
    CachedImageView,
    LookupView,
    ReceivingConfirmView,
    ReceivingScanView,
    RegisterView,
    SettingsView,
    SharedCatalogModerationView,
    SharedCatalogSubmitView,
)

urlpatterns = [
    path("product-intel/lookup/", LookupView.as_view(), name="product-intel-lookup"),
    path("product-intel/register/", RegisterView.as_view(), name="product-intel-register"),
    path("product-intel/settings/", SettingsView.as_view(), name="product-intel-settings"),
    path(
        "product-intel/shared/submit/",
        SharedCatalogSubmitView.as_view(),
        name="product-intel-shared-submit",
    ),
    path(
        "product-intel/shared/moderation/",
        SharedCatalogModerationView.as_view(),
        name="product-intel-shared-moderation",
    ),
    path(
        "product-intel/shared/<uuid:pk>/moderate/",
        SharedCatalogModerationView.as_view(),
        name="product-intel-shared-moderate",
    ),
    path("product-intel/batches/", BatchView.as_view(), name="product-intel-batches"),
    path(
        "product-intel/batches/<uuid:pk>/",
        BatchDetailView.as_view(),
        name="product-intel-batch-detail",
    ),
    path(
        "product-intel/batches/<uuid:pk>/items/",
        BatchItemView.as_view(),
        name="product-intel-batch-items",
    ),
    path(
        "product-intel/batches/<uuid:pk>/confirm/",
        BatchConfirmView.as_view(),
        name="product-intel-batch-confirm",
    ),
    path(
        "product-intel/receiving/scan/",
        ReceivingScanView.as_view(),
        name="product-intel-receiving-scan",
    ),
    path(
        "product-intel/receiving/confirm/",
        ReceivingConfirmView.as_view(),
        name="product-intel-receiving-confirm",
    ),
    path(
        "product-intel/cache/<uuid:pk>/image/",
        CachedImageView.as_view(),
        name="product-intel-cache-image",
    ),
    path(
        "product-intel/recognize/",
        AIRecognitionView.as_view(),
        name="product-intel-recognize",
    ),
]
