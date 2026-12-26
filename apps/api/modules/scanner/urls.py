from django.urls import path

from .views import (
    EventAckView,
    InventoryPairingCreateView,
    InventoryPendingEventsView,
    PairingClaimView,
    PairingCreateView,
    PairingRevokeView,
    PendingEventsView,
    ScanCreateView,
    ScannerDisconnectView,
    ScannerEventStatusView,
    ScannerHeartbeatView,
    ScannerSessionListView,
    ScannerSessionRevokeView,
    ScannerSessionStatusView,
)

urlpatterns = [
    # Cashier terminal (JWT).
    path("scanner/pairings/", PairingCreateView.as_view(), name="scanner-pairing-create"),
    path(
        "scanner/inventory/pairings/",
        InventoryPairingCreateView.as_view(),
        name="scanner-inventory-pairing-create",
    ),
    path(
        "scanner/pairings/<uuid:pk>/revoke/",
        PairingRevokeView.as_view(),
        name="scanner-pairing-revoke",
    ),
    path("scanner/sessions/", ScannerSessionListView.as_view(), name="scanner-session-list"),
    path(
        "scanner/sessions/<uuid:pk>/",
        ScannerSessionRevokeView.as_view(),
        name="scanner-session-revoke",
    ),
    path(
        "scanner/sessions/<uuid:pk>/revoke/",
        ScannerSessionRevokeView.as_view(),
        name="scanner-session-revoke-alt",
    ),
    path("scanner/events/pending/", PendingEventsView.as_view(), name="scanner-events-pending"),
    path(
        "scanner/inventory/events/pending/",
        InventoryPendingEventsView.as_view(),
        name="scanner-inventory-events-pending",
    ),
    path("scanner/events/<uuid:pk>/ack/", EventAckView.as_view(), name="scanner-event-ack"),
    # Phone (scanner-session token).
    path("scanner/pairings/claim/", PairingClaimView.as_view(), name="scanner-pairing-claim"),
    path("scanner/session/", ScannerSessionStatusView.as_view(), name="scanner-session-status"),
    path(
        "scanner/session/heartbeat/",
        ScannerHeartbeatView.as_view(),
        name="scanner-session-heartbeat",
    ),
    path(
        "scanner/session/disconnect/",
        ScannerDisconnectView.as_view(),
        name="scanner-session-disconnect",
    ),
    path("scanner/events/", ScanCreateView.as_view(), name="scanner-event-create"),
    path(
        "scanner/events/<uuid:pk>/",
        ScannerEventStatusView.as_view(),
        name="scanner-event-status",
    ),
]
