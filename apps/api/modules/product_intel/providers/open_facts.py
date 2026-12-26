"""Free Open Facts product metadata providers.

These services are useful for name/brand/category suggestions only. Their
community data is not a source of a shop's selling price, cost or stock.
"""

from __future__ import annotations

from urllib.parse import quote

from .base import LookupProvider, LookupResult, ProviderUnavailable
from .http import safe_get


class OpenFactsProvider(LookupProvider):
    host = ""
    name = "open_facts"
    attribution = "Open Facts contributors"
    product_path = "/api/v2/product/{barcode}.json"

    def __init__(self, *, timeout=(2.0, 4.0), transport=None):
        self.timeout = timeout
        self.transport = transport
        self.enabled = bool(self.host)

    def lookup(self, barcode: str) -> LookupResult | None:
        if not self.enabled:
            return None
        url = f"https://{self.host}{self.product_path.format(barcode=quote(barcode, safe=''))}"
        response = safe_get(
            url,
            allowed_hosts={self.host},
            timeout=self.timeout,
            transport=self.transport,
        )
        if response.status_code == 404:
            return None
        try:
            data = response.json()
        except (TypeError, ValueError) as exc:
            raise ProviderUnavailable("The provider returned invalid JSON.") from exc
        if not isinstance(data, dict) or data.get("status") == 0:
            return None
        product = data.get("product")
        if not isinstance(product, dict):
            return None
        name = str(product.get("product_name") or product.get("product_name_en") or "").strip()
        if not name:
            return None
        source_url = f"https://{self.host}/product/{quote(barcode, safe='')}"
        return LookupResult(
            name=name[:255],
            brand=str(product.get("brands") or "").split(",")[0].strip()[:120],
            category=str(product.get("categories") or "").split(",")[0].strip()[:120],
            pack_size=str(product.get("quantity") or "").strip()[:64],
            image_url=str(product.get("image_url") or product.get("image_front_url") or "")[:500],
            source_url=source_url,
            external_id=str(product.get("code") or barcode)[:64],
            provider=self.name,
            attribution=self.attribution,
        )


class OpenFoodFactsProvider(OpenFactsProvider):
    host = "world.openfoodfacts.org"
    name = "open_food_facts"
    attribution = "Open Food Facts contributors (ODbL)"


class OpenBeautyFactsProvider(OpenFactsProvider):
    host = "world.openbeautyfacts.org"
    name = "open_beauty_facts"
    attribution = "Open Beauty Facts contributors (ODbL)"


class OpenProductsFactsProvider(OpenFactsProvider):
    host = "world.openproductsfacts.org"
    name = "open_products_facts"
    attribution = "Open Products Facts contributors (ODbL)"
