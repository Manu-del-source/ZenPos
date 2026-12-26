"""SSRF-resistant retrieval of a cached, provider-supplied product image."""

from __future__ import annotations

from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import LookupCacheEntry
from .providers.base import ProviderUnavailable
from .providers.http import safe_get

_ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def cached_image_response(*, cache_id, organization, transport=None) -> HttpResponse:
    """Fetch an image belonging to this tenant's cache row, never a raw URL.

    The browser supplies only a cache UUID. Redirects, SVG, credentials,
    private addresses, oversized responses and non-image content are refused.
    """
    entry = LookupCacheEntry.objects.filter(
        pk=cache_id,
        organization=organization,
        expires_at__gt=timezone.now(),
    ).first()
    if entry is None or not entry.image_url:
        raise ValidationError({"detail": "No cached product image is available."})
    try:
        response = safe_get(
            entry.image_url,
            allowed_hosts=None,
            timeout=(2.0, 5.0),
            headers={"Accept": "image/avif,image/webp,image/png,image/jpeg,image/gif"},
            max_bytes=2_000_000,
            transport=transport,
        )
    except ProviderUnavailable as exc:
        raise ValidationError({"detail": "The product image could not be loaded safely."}) from exc
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
    if response.status_code != 200 or content_type not in _ALLOWED_TYPES:
        raise ValidationError({"detail": "The cached image has an unsupported content type."})
    content = response.content
    if not content or len(content) > 2_000_000:
        raise ValidationError({"detail": "The cached image is empty or too large."})
    result = HttpResponse(content, content_type=content_type)
    result["Cache-Control"] = "private, max-age=3600"
    result["X-Content-Type-Options"] = "nosniff"
    result["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return result
