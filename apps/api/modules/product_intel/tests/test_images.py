from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.product_intel.images import cached_image_response
from modules.product_intel.models import LookupCacheEntry

pytestmark = pytest.mark.django_db


class ImageResponse:
    status_code = 200
    headers = {"Content-Type": "image/png"}
    content = b"bounded-image"
    _content_consumed = True


def cache_entry(organization, **overrides):
    values = {
        "organization": organization,
        "barcode": "4006381333931",
        "status": LookupCacheEntry.Status.FOUND,
        "payload": {},
        "image_url": "https://images.example.com/product.png",
        "expires_at": timezone.now() + timedelta(minutes=10),
    }
    values.update(overrides)
    return LookupCacheEntry.objects.create(**values)


def public_dns(monkeypatch):
    monkeypatch.setattr(
        "modules.product_intel.providers.http.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )


def test_cached_image_is_tenant_scoped_unexpired_and_bounded(
    monkeypatch, organization, other_organization
):
    public_dns(monkeypatch)
    entry = cache_entry(organization)
    calls = []

    def transport(*args, **kwargs):
        calls.append((args, kwargs))
        return ImageResponse()

    response = cached_image_response(
        cache_id=entry.pk, organization=organization, transport=transport
    )
    assert response.content == b"bounded-image"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert calls[0][1]["allow_redirects"] is False

    with pytest.raises(ValidationError):
        cached_image_response(
            cache_id=entry.pk, organization=other_organization, transport=transport
        )
    assert len(calls) == 1


def test_expired_cache_image_is_not_retrieved(monkeypatch, organization):
    public_dns(monkeypatch)
    entry = cache_entry(organization, expires_at=timezone.now() - timedelta(seconds=1))

    def transport(*args, **kwargs):
        raise AssertionError("expired image must not trigger network access")

    with pytest.raises(ValidationError):
        cached_image_response(cache_id=entry.pk, organization=organization, transport=transport)
