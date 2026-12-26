"""Optional UPCitemdb adapter; disabled unless a server-side key is set."""

from __future__ import annotations

import os
from urllib.parse import quote

from .base import LookupProvider, LookupResult, ProviderUnavailable
from .http import safe_get


class UPCItemDBProvider(LookupProvider):
    name = "upcitemdb"
    attribution = "UPCitemdb"
    host = "api.upcitemdb.com"

    def __init__(self, *, api_key=None, timeout=(2.0, 4.0), transport=None):
        self.api_key = str(
            api_key if api_key is not None else os.environ.get("UPCITEMDB_API_KEY", "")
        ).strip()
        self.timeout = timeout
        self.transport = transport
        self.enabled = bool(self.api_key)

    def lookup(self, barcode: str) -> LookupResult | None:
        if not self.enabled:
            return None
        # The key stays in this server-side request. It is never included in a
        # LookupResult, cache payload, audit snapshot or browser response.
        url = f"https://{self.host}/prod/trial/lookup?upc={quote(barcode, safe='')}"
        response = safe_get(
            url,
            allowed_hosts={self.host},
            timeout=self.timeout,
            headers={"user_key": self.api_key},
            transport=self.transport,
        )
        if response.status_code == 404:
            return None
        try:
            data = response.json()
        except (TypeError, ValueError) as exc:
            raise ProviderUnavailable("UPCitemdb returned invalid JSON.") from exc
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return None
        item = items[0] if isinstance(items[0], dict) else {}
        name = str(item.get("title") or item.get("brand") or "").strip()
        if not name:
            return None
        images = item.get("images") or []
        image_url = images[0] if images and isinstance(images[0], str) else ""
        return LookupResult(
            name=name[:255],
            brand=str(item.get("brand") or "")[:120],
            category=str(item.get("category") or "")[:120],
            pack_size=str(item.get("size") or "")[:64],
            image_url=image_url[:500],
            source_url=str(item.get("link") or "")[:500],
            external_id=str(item.get("upc") or barcode)[:64],
            provider=self.name,
            attribution=self.attribution,
        )
