"""Provider discovery; free providers are available without credentials."""

from __future__ import annotations

import os

from .open_facts import (
    OpenBeautyFactsProvider,
    OpenFoodFactsProvider,
    OpenProductsFactsProvider,
)
from .upcitemdb import UPCItemDBProvider


def default_providers(*, timeout=(2.0, 4.0), transport=None):
    """Return enabled adapters in a deterministic, bounded order.

    UPCitemdb is constructed but disabled when its server-side key is absent;
    no paid or commercial request is made by default.
    """
    return [
        OpenFoodFactsProvider(timeout=timeout, transport=transport),
        OpenBeautyFactsProvider(timeout=timeout, transport=transport),
        OpenProductsFactsProvider(timeout=timeout, transport=transport),
        UPCItemDBProvider(timeout=timeout, transport=transport),
    ]


def provider_timeout():
    try:
        seconds = float(os.environ.get("PRODUCT_LOOKUP_TIMEOUT_SECONDS", "4"))
    except ValueError:
        seconds = 4.0
    seconds = min(max(seconds, 0.5), 10.0)
    return (min(2.0, seconds), seconds)
