"""Intelligent product identification: barcode utilities, external lookup
providers, automatic SKU generation, shared catalogue and optional AI
recognition.

This module sits above ``catalog`` so it can read and write products and
barcodes, but it never introduces a second inventory system: every stock
movement still flows through ``inventory.services.apply_stock_movement`` and
every receipt through the purchasing goods-received-note flow.
"""
