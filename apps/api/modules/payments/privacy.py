"""Data minimization at the M-Pesa persistence boundary.

Phone numbers are supplied to Daraja for the current STK request only. The
payment ledger needs amount, status, and opaque provider identifiers, not
subscriber details, free-form provider messages, or callback credentials.
"""

import re

REDACTED = "***redacted***"
_REDACTED_KEYS = frozenset({
    "Password", "access_token", "PartyA", "PhoneNumber", "CallBackURL",
})
_ALLOWED_KEYS = frozenset({
    "Amount", "BusinessShortCode", "Timestamp", "TransactionType", "PartyB",
    "CheckoutRequestID", "MerchantRequestID", "ResponseCode", "ResultCode",
    "errorCode", "status_code",
})
_PHONE = re.compile(r"(?:\+?254[17]\d{8}|0[17]\d{8})")


def safe_provider_payload(payload):
    """Keep only scalar diagnostic fields; never retain the full provider body."""
    if not isinstance(payload, dict):
        return {}
    safe = {}
    for key, value in payload.items():
        if key in _REDACTED_KEYS:
            safe[key] = REDACTED
        elif key in _ALLOWED_KEYS and isinstance(value, (str, int, float, bool)):
            if _PHONE.search(str(value)):
                safe[key] = REDACTED
            else:
                safe[key] = value
    return safe


def callback_summary(callback):
    """Only the reconciliation facts; the original callback is not persisted."""
    return {
        "checkout_request_id": callback.checkout_request_id,
        "success": callback.success,
        "amount": str(callback.amount) if callback.amount is not None else None,
        "provider_reference": callback.provider_reference,
    }
