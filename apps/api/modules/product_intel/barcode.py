"""Shared barcode normalization and validation for scan-to-inventory.

The scanner stores the operator's original value, while lookups use a small
set of canonical candidates.  EAN-8 is a separate GTIN and is deliberately
*not* padded into an EAN-13. UPC-A and UPC-E can be represented as EAN-13, so
those representations are offered as additional candidates rather than
rewriting the barcode saved on a product.
"""

from __future__ import annotations

import re

BARCODE_FORMATS = ("EAN_13", "EAN_8", "UPC_A", "UPC_E", "CODE_128", "CODE_39")

_PATTERNS = {
    "EAN_13": re.compile(r"^\d{13}$"),
    "EAN_8": re.compile(r"^\d{8}$"),
    "UPC_A": re.compile(r"^\d{12}$"),
    "UPC_E": re.compile(r"^(?:\d{6}|\d{8})$"),
    "CODE_128": re.compile(r"^[\x21-\x7e]{1,64}$"),
    "CODE_39": re.compile(r"^[A-Z0-9\-.$/+% ]{1,64}$"),
}
_PRINTABLE = re.compile(r"^[\x20-\x7e]+$")
_FORMAT_ALIASES = {
    "EAN13": "EAN_13",
    "EAN8": "EAN_8",
    "UPCA": "UPC_A",
    "UPCE": "UPC_E",
    "CODE128": "CODE_128",
    "CODE39": "CODE_39",
}


def normalize_spacing(value) -> str:
    """Remove reader control characters and surrounding whitespace.

    Leading zeroes and meaningful internal spaces (Code 39) are preserved.
    """
    if value is None:
        return ""
    # Readers commonly append CR/LF or a tab. Remove only those terminators;
    # embedded NUL/control characters remain visible so validation can reject
    # them instead of merging two different codes into one.
    return str(value).strip().rstrip("\r\n\t").strip()


def normalize_format_name(barcode_format) -> str:
    value = str(barcode_format or "").strip().upper().replace("-", "_").replace(" ", "_")
    value = _FORMAT_ALIASES.get(value, value)
    return value if value in _PATTERNS else ""


def calculate_check_digit(body: str) -> str:
    """Calculate a GS1 check digit for an EAN/UPC body.

    Weighting starts at 3 for the right-most body digit and alternates 1, 3;
    this one implementation covers EAN-13, EAN-8 and UPC-A.
    """
    if not body or not body.isdigit():
        raise ValueError("A numeric barcode body is required.")
    total = sum(
        (3 if index % 2 == 0 else 1) * int(digit) for index, digit in enumerate(reversed(body))
    )
    return str((10 - total % 10) % 10)


def _expand_upc_e(value: str) -> str | None:
    """Return a 12-digit UPC-A, including its check digit, for UPC-E.

    Six-digit input omits both number system and check digit; number system 0
    is used and the check digit is calculated. Eight-digit input includes both
    and is checked by :func:`is_valid_check_digit` before expansion.
    """
    if len(value) == 8:
        number_system, six, supplied_check = value[0], value[1:7], value[7]
    elif len(value) == 6:
        number_system, six, supplied_check = "0", value, None
    else:
        return None
    if number_system not in "01" or not six.isdigit():
        return None
    d1, d2, d3, d4, d5, d6 = six
    if d6 in "012":
        body = number_system + d1 + d2 + d6 + "0000" + d3 + d4 + d5
    elif d6 == "3":
        body = number_system + d1 + d2 + d3 + "00000" + d4 + d5
    elif d6 == "4":
        body = number_system + d1 + d2 + d3 + d4 + "00000" + d5
    else:
        body = number_system + d1 + d2 + d3 + d4 + d5 + "0000" + d6
    if len(body) != 11:
        return None
    check = calculate_check_digit(body)
    if supplied_check is not None and supplied_check != check:
        return None
    return body + check


def expand_to_ean13(barcode: str, *, fmt: str | None = None) -> str | None:
    """Return an equivalent EAN-13 where the symbology has one.

    EAN-8 and variable-length symbologies return ``None``; they are looked up
    by their own exact value instead of being silently changed into another
    GTIN.
    """
    fmt = normalize_format_name(fmt or "") or detect_format(barcode)
    if fmt == "EAN_13" and _PATTERNS["EAN_13"].match(barcode):
        return barcode
    if fmt == "UPC_A" and _PATTERNS["UPC_A"].match(barcode):
        return "0" + barcode
    if fmt == "UPC_E":
        upc_a = _expand_upc_e(barcode)
        return "0" + upc_a if upc_a else None
    return None


def is_valid_check_digit(barcode: str, *, fmt: str | None = None) -> bool:
    """Validate a retail check digit when the supplied format defines one.

    Six-digit UPC-E has no check digit in the input and therefore passes this
    check; its expanded UPC-A check digit is calculated during normalization.
    Code 128 and Code 39 have no universal GS1 check digit.
    """
    fmt = normalize_format_name(fmt or "") or detect_format(barcode)
    if fmt == "EAN_13" and len(barcode) == 13 and barcode.isdigit():
        return barcode[-1] == calculate_check_digit(barcode[:-1])
    if fmt == "EAN_8" and len(barcode) == 8 and barcode.isdigit():
        return barcode[-1] == calculate_check_digit(barcode[:-1])
    if fmt == "UPC_A" and len(barcode) == 12 and barcode.isdigit():
        return barcode[-1] == calculate_check_digit(barcode[:-1])
    if fmt == "UPC_E" and len(barcode) == 8:
        return _expand_upc_e(barcode) is not None
    return True


def detect_format(barcode: str) -> str:
    """Detect a format from shape and, where possible, its check digit."""
    if not barcode:
        return ""
    if _PATTERNS["EAN_13"].match(barcode):
        # Preserve the retail shape even when its check digit is wrong so the
        # caller can warn/reject it instead of reclassifying it as Code 128.
        return "EAN_13"
    if _PATTERNS["UPC_A"].match(barcode):
        return "UPC_A"
    if _PATTERNS["EAN_8"].match(barcode) and is_valid_check_digit(barcode, fmt="EAN_8"):
        return "EAN_8"
    if len(barcode) == 8 and barcode.isdigit():
        if _expand_upc_e(barcode):
            return "UPC_E"
        # Keep an invalid fixed-width retail code visible as a failed EAN-8
        # check rather than silently treating it as a variable-length code.
        return "EAN_8"
    if _PATTERNS["CODE_128"].match(barcode):
        return "CODE_128"
    if _PATTERNS["CODE_39"].match(barcode.upper()):
        return "CODE_39"
    return ""


def normalize_barcode(barcode: str, *, barcode_format: str = "") -> str:
    """Return the canonical value used for cache keys and duplicate checks."""
    value = normalize_spacing(barcode)
    if not value:
        return ""
    fmt = normalize_format_name(barcode_format) or detect_format(value)
    if fmt == "CODE_39":
        return value.upper()
    expanded = expand_to_ean13(value, fmt=fmt)
    return expanded or value


def barcode_candidates(barcode: str, *, barcode_format: str = "") -> tuple[str, ...]:
    """Return safe exact-match candidates, preserving the original value.

    No candidate is generated by guessing a missing digit or changing a
    product's pack size. The first candidate is the canonical cache key.
    """
    value = normalize_spacing(barcode)
    if not value:
        return ()
    fmt = normalize_format_name(barcode_format) or detect_format(value)
    candidates = [normalize_barcode(value, barcode_format=fmt), value]
    if fmt == "CODE_39":
        candidates.append(value.upper())
    if fmt == "UPC_A" and len(value) == 12:
        candidates.append("0" + value)
    elif fmt == "EAN_13" and value.startswith("0") and len(value) == 13:
        candidates.append(value[1:])
    elif fmt == "UPC_E":
        upc_a = _expand_upc_e(value)
        if upc_a:
            candidates.extend((upc_a, "0" + upc_a))
    # Stable de-duplication, without truthiness tricks for numeric strings.
    return tuple(dict.fromkeys(candidate for candidate in candidates if candidate))


def validate_barcode(barcode: str, *, barcode_format: str = "") -> tuple[str, str, bool]:
    """Return ``(original_clean_value, format, check_digit_ok)``.

    A bad check digit is reported to the operator instead of being silently
    corrected. Empty, overlong, non-printable and wrongly shaped values raise
    ``ValueError`` with a safe message suitable for an API validation error.
    """
    value = normalize_spacing(barcode)
    if not value:
        raise ValueError("A barcode is required.")
    if len(value) > 64:
        raise ValueError("Barcode is too long.")
    if not _PRINTABLE.match(value):
        raise ValueError("Barcode contains unsupported characters.")
    fmt = normalize_format_name(barcode_format) or detect_format(value)
    if barcode_format and not normalize_format_name(barcode_format):
        raise ValueError("Unsupported barcode format.")
    if fmt and not _PATTERNS[fmt].match(value.upper() if fmt == "CODE_39" else value):
        raise ValueError(f"Barcode does not match the {fmt.replace('_', '-')} format.")
    if value and set(value) == {"0"}:
        raise ValueError("This barcode is not a valid product code.")
    return value, fmt, is_valid_check_digit(value, fmt=fmt)
