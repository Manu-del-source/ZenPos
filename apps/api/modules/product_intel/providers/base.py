"""Provider contract and the non-sensitive metadata result shape."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LookupResult:
    name: str = ""
    brand: str = ""
    category: str = ""
    pack_size: str = ""
    image_url: str = ""
    source_url: str = ""
    external_id: str = ""
    provider: str = ""
    attribution: str = ""
    extra: dict = field(default_factory=dict)

    def metadata(self) -> dict:
        """Only fields safe to prefill a registration form.

        Deliberately no price, cost, stock, supplier, tenant or sales fields.
        ``pack_size`` is descriptive text, not a unit conversion instruction.
        """
        values = {
            "name": self.name,
            "brand": self.brand,
            "category": self.category,
            "pack_size": self.pack_size,
            "image_url": self.image_url,
            "source_url": self.source_url,
            "external_id": self.external_id,
            "provider": self.provider,
            "attribution": self.attribution,
        }
        return {key: value for key, value in values.items() if value not in (None, "")}


class ProviderUnavailable(Exception):
    """A provider timeout, rate limit or malformed response.

    This is expected operational noise, not a registration failure. The lookup
    service records a safe warning and continues to the next provider.
    """


class LookupProvider:
    name = "provider"
    attribution = ""
    enabled = True

    def lookup(self, barcode: str) -> LookupResult | None:
        raise NotImplementedError
