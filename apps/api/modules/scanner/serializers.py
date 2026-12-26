from rest_framework import serializers

from .models import ScannerEvent, ScannerMode


class PairingCreateSerializer(serializers.Serializer):
    branch = serializers.UUIDField()
    till = serializers.UUIDField()
    cash_session = serializers.UUIDField()


class InventoryPairingCreateSerializer(serializers.Serializer):
    employee = serializers.UUIDField()
    branch = serializers.UUIDField()
    mode = serializers.ChoiceField(choices=ScannerMode.choices)
    operation = serializers.CharField(max_length=64, trim_whitespace=True)

    def validate_mode(self, value):
        if value == ScannerMode.CHECKOUT:
            raise serializers.ValidationError("Use the checkout pairing endpoint for checkout.")
        return value


class InventoryEventQuerySerializer(serializers.Serializer):
    employee = serializers.UUIDField()
    branch = serializers.UUIDField()
    mode = serializers.ChoiceField(choices=ScannerMode.choices)
    operation = serializers.CharField(max_length=64, trim_whitespace=True)

    def validate_mode(self, value):
        if value == ScannerMode.CHECKOUT:
            raise serializers.ValidationError("Use the checkout pending-events endpoint.")
        return value


class PairingClaimSerializer(serializers.Serializer):
    pairing_token = serializers.CharField(max_length=512, trim_whitespace=True)
    device_label = serializers.CharField(
        max_length=80, required=False, allow_blank=True, default=""
    )


class ScanCreateSerializer(serializers.Serializer):
    client_event_id = serializers.UUIDField()
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    barcode_format = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )


class EventAckSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=ScannerEvent.Outcome.choices)
    product = serializers.UUIDField(required=False, allow_null=True)
    mode = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    operation = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    reason = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default="", trim_whitespace=True
    )

    def validate_reason(self, value):
        if value and not all(char.islower() or char.isdigit() or char == "_" for char in value):
            raise serializers.ValidationError("Reason must be a short code.")
        return value


def session_payload(session) -> dict:
    return {
        "id": str(session.pk),
        "status": session.status,
        "device_label": session.device_label,
        "branch": str(session.branch_id),
        "branch_name": session.branch.name,
        "till": str(session.till_id) if session.till_id else None,
        "till_name": session.till.name if session.till_id else "",
        "cash_session": str(session.cash_session_id) if session.cash_session_id else None,
        "cashier": session.cashier.get_username(),
        "employee": str(session.employee_id) if session.employee_id else None,
        "mode": session.mode,
        "operation": session.operation,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "last_seen_at": session.last_seen_at.isoformat() if session.last_seen_at else None,
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


def event_payload(event, *, duplicate=False) -> dict:
    return {
        "id": str(event.pk),
        "client_event_id": str(event.client_event_id),
        "barcode": event.barcode,
        "barcode_format": event.barcode_format,
        "branch": str(event.branch_id),
        "employee": str(event.employee_id) if event.employee_id else None,
        "mode": event.mode,
        "operation": event.operation,
        "status": event.status,
        "outcome": event.outcome,
        "outcome_reason": event.outcome_reason,
        "product": str(event.product_id) if event.product_id else None,
        "product_name": event.product_name,
        "created_at": event.created_at.isoformat() if event.created_at else None,
        "expires_at": event.expires_at.isoformat() if event.expires_at else None,
        "acked_at": event.acked_at.isoformat() if event.acked_at else None,
        "duplicate": duplicate,
    }
