from rest_framework import serializers

from .models import ScannerEvent


class PairingCreateSerializer(serializers.Serializer):
    branch = serializers.UUIDField()
    till = serializers.UUIDField()
    cash_session = serializers.UUIDField()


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
        "till": str(session.till_id),
        "till_name": session.till.name,
        "cash_session": str(session.cash_session_id),
        "cashier": session.cashier.get_username(),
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
