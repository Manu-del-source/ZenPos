"""Optional, disabled-by-default product image recognition adapter.

No AI package, paid SDK or cloud account is required by ZenPOS. An installation
may configure a compatible HTTPS recognition endpoint; without one the API
returns a clear disabled response and the normal manual form remains usable.
Recognition results are suggestions only and never create a product itself.
"""

from __future__ import annotations

import hashlib
import os
from urllib.parse import urlsplit

from .lookup import clean_metadata
from .providers.base import ProviderUnavailable
from .providers.http import safe_post


class RecognitionDisabled(Exception):
    pass


def recognition_config():
    url = os.environ.get("ZENPOS_AI_RECOGNITION_URL", "").strip()
    key = os.environ.get("ZENPOS_AI_API_KEY", "").strip()
    return url, key


def recognize_image(*, image, enabled: bool, transport=None) -> dict:
    if not enabled:
        raise RecognitionDisabled("AI recognition is disabled for this organization.")
    url, key = recognition_config()
    if not url:
        raise RecognitionDisabled("AI recognition is not configured; use manual registration.")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise RecognitionDisabled("The recognition endpoint must be an explicit HTTPS URL.")
    content = image.read(2_000_001)
    if not content or len(content) > 2_000_000:
        raise RecognitionDisabled("Choose an image smaller than 2 MB.")
    image.seek(0)
    digest = hashlib.sha256(content).hexdigest()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        response = safe_post(
            url,
            allowed_hosts={parsed.hostname.lower()},
            timeout=(2.0, 8.0),
            headers=headers,
            files={
                "image": (
                    getattr(image, "name", "product.jpg")[:120],
                    content,
                    "application/octet-stream",
                )
            },
            data={"image_sha256": digest},
            max_bytes=100_000,
            transport=transport,
        )
        payload = response.json()
    except (ProviderUnavailable, TypeError, ValueError) as exc:
        raise RecognitionDisabled(
            "Recognition is temporarily unavailable; enter the product manually."
        ) from exc
    raw_suggestions = payload.get("suggestions", []) if isinstance(payload, dict) else []
    suggestions = []
    for raw in raw_suggestions[:5] if isinstance(raw_suggestions, list) else []:
        if not isinstance(raw, dict):
            continue
        metadata = clean_metadata(raw)
        if metadata.get("name"):
            suggestions.append(metadata)
    return {
        "image_sha256": digest,
        "suggestions": suggestions,
        "requires_confirmation": True,
        "message": "Review every field and confirm registration manually; no product was created.",
    }
