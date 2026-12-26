import pytest

from modules.product_intel.barcode import (
    barcode_candidates,
    calculate_check_digit,
    expand_to_ean13,
    is_valid_check_digit,
    normalize_barcode,
    validate_barcode,
)
from modules.product_intel.providers.base import ProviderUnavailable
from modules.product_intel.providers.http import safe_get, validate_remote_url


def test_ean_and_upc_check_digit_vectors():
    assert calculate_check_digit("400638133393") == "1"
    assert is_valid_check_digit("4006381333931", fmt="EAN_13")
    assert is_valid_check_digit("036000291452", fmt="UPC_A")
    assert is_valid_check_digit("96385074", fmt="EAN_8")
    assert expand_to_ean13("036000291452", fmt="UPC_A") == "0036000291452"
    assert expand_to_ean13("96385074", fmt="EAN_8") is None


def test_upc_e_expansion_and_candidates_preserve_original():
    expanded = expand_to_ean13("01234565", fmt="UPC_E")
    assert expanded == "0012345000065"
    candidates = barcode_candidates("01234565", barcode_format="UPC_E")
    assert "01234565" in candidates
    assert expanded in candidates
    assert normalize_barcode("036000291452", barcode_format="UPC_A") == "0036000291452"


def test_invalid_check_digit_is_reported_not_silently_corrected():
    value, fmt, check_ok = validate_barcode("4006381333932")
    assert value == "4006381333932"
    assert fmt == "EAN_13"
    assert check_ok is False
    value, fmt, check_ok = validate_barcode("96385075")
    assert fmt == "EAN_8"
    assert check_ok is False


def test_manual_code_and_code39_normalization():
    assert validate_barcode(" internal-123 ") == ("internal-123", "CODE_128", True)
    assert normalize_barcode("abc-123", barcode_format="CODE_39") == "ABC-123"
    with pytest.raises(ValueError):
        validate_barcode("0000000000000")
    with pytest.raises(ValueError):
        validate_barcode("abc\x00def")


def test_ssrf_rejects_private_addresses(monkeypatch):
    monkeypatch.setattr(
        "modules.product_intel.providers.http.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(ProviderUnavailable):
        validate_remote_url("https://images.example.com/product.jpg", allowed_hosts=None)


def test_streamed_response_is_buffered_with_a_hard_byte_cap(monkeypatch):
    monkeypatch.setattr(
        "modules.product_intel.providers.http.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )

    class StreamedResponse:
        status_code = 200
        headers = {}
        _content_consumed = False

        def iter_content(self, chunk_size):
            yield b"abc"
            yield b"def"

        @property
        def content(self):
            if not self._content_consumed:
                raise AssertionError("unbounded content read")
            return self._content

    response = safe_get(
        "https://images.example.com/product.jpg",
        allowed_hosts={"images.example.com"},
        max_bytes=6,
        transport=lambda *args, **kwargs: StreamedResponse(),
    )
    assert response.content == b"abcdef"
    with pytest.raises(ProviderUnavailable):
        safe_get(
            "https://images.example.com/product.jpg",
            allowed_hosts={"images.example.com"},
            max_bytes=5,
            transport=lambda *args, **kwargs: StreamedResponse(),
        )


def test_ssrf_requires_https_and_an_allowed_host(monkeypatch):
    monkeypatch.setattr(
        "modules.product_intel.providers.http.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )
    with pytest.raises(ProviderUnavailable):
        validate_remote_url("http://images.example.com/product.jpg", allowed_hosts=None)
    with pytest.raises(ProviderUnavailable):
        validate_remote_url(
            "https://other.example.com/product.jpg", allowed_hosts={"images.example.com"}
        )
