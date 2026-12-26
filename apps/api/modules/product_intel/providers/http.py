"""Small, dependency-free HTTP safety layer for lookup and image fetches."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import requests

from .base import ProviderUnavailable

DEFAULT_TIMEOUT = (2.0, 4.0)
MAX_BYTES = 1_500_000


def _public_addresses(hostname: str):
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ProviderUnavailable("The lookup host could not be resolved.") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise ProviderUnavailable("The lookup host did not resolve.")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ProviderUnavailable("The lookup host returned an invalid address.") from exc
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ProviderUnavailable("Private or local network addresses are not allowed.")


def validate_remote_url(url: str, *, allowed_hosts: set[str] | tuple[str, ...] | None) -> str:
    """Validate scheme, host, port and resolved address before any request.

    ``allowed_hosts=None`` is used only for provider-supplied image URLs; the
    address checks still prohibit loopback, private and link-local targets.
    """
    try:
        parsed = urlsplit(str(url or ""))
    except ValueError as exc:
        raise ProviderUnavailable("The remote URL is invalid.") from exc
    hostname = (parsed.hostname or "").lower().rstrip(".")
    allowed = {host.lower().rstrip(".") for host in (allowed_hosts or ())}
    if parsed.scheme.lower() != "https" or (allowed_hosts is not None and hostname not in allowed):
        raise ProviderUnavailable("The remote URL host is not allowed.")
    if not hostname:
        raise ProviderUnavailable("The remote URL host is required.")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ProviderUnavailable("The remote URL contains unsupported connection details.")
    _public_addresses(hostname)
    return parsed.geturl()


def safe_get(
    url: str,
    *,
    allowed_hosts: set[str] | tuple[str, ...] | None,
    timeout=DEFAULT_TIMEOUT,
    headers: dict | None = None,
    max_bytes: int = MAX_BYTES,
    transport=None,
):
    """GET one HTTPS resource without redirects or unbounded downloads.

    ``transport`` is an injectable test seam with the same keyword contract as
    ``requests.Session.get``. Production uses a fresh Session so credentials
    and cookies are never shared between tenants or providers.
    """
    clean_url = validate_remote_url(url, allowed_hosts=allowed_hosts)
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "ZenPOS-Product-Lookup/1.0",
        **(headers or {}),
    }
    try:
        if transport is not None:
            response = transport(
                clean_url,
                timeout=timeout,
                headers=request_headers,
                allow_redirects=False,
            )
        else:
            with requests.Session() as session:
                response = session.get(
                    clean_url,
                    timeout=timeout,
                    headers=request_headers,
                    allow_redirects=False,
                    stream=True,
                )
                return _checked_response(response, max_bytes=max_bytes)
    except ProviderUnavailable:
        raise
    except (requests.RequestException, OSError, ValueError) as exc:
        raise ProviderUnavailable("The external lookup service is unavailable.") from exc
    return _checked_response(response, max_bytes=max_bytes)


def safe_post(
    url: str,
    *,
    allowed_hosts: set[str] | tuple[str, ...],
    timeout=DEFAULT_TIMEOUT,
    headers: dict | None = None,
    files: dict | None = None,
    data: dict | None = None,
    max_bytes: int = MAX_BYTES,
    transport=None,
):
    """POST a bounded multipart request to an explicitly allowed HTTPS host."""
    clean_url = validate_remote_url(url, allowed_hosts=allowed_hosts)
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "ZenPOS-AI-Recognition/1.0",
        **(headers or {}),
    }
    try:
        if transport is not None:
            response = transport(
                clean_url,
                timeout=timeout,
                headers=request_headers,
                files=files,
                data=data,
                allow_redirects=False,
            )
        else:
            with requests.Session() as session:
                response = session.post(
                    clean_url,
                    timeout=timeout,
                    headers=request_headers,
                    files=files,
                    data=data,
                    allow_redirects=False,
                    stream=True,
                )
                return _checked_response(response, max_bytes=max_bytes)
    except ProviderUnavailable:
        raise
    except (requests.RequestException, OSError, ValueError) as exc:
        raise ProviderUnavailable("The recognition service is unavailable.") from exc
    return _checked_response(response, max_bytes=max_bytes)


def _checked_response(response, *, max_bytes: int):
    status = getattr(response, "status_code", 0)
    if status in (401, 403, 429) or status >= 500:
        raise ProviderUnavailable("The external lookup service refused or throttled the request.")
    if status == 404:
        return response
    if status < 200 or status >= 300:
        raise ProviderUnavailable("The external lookup service returned an unexpected response.")
    length = getattr(response, "headers", {}).get("Content-Length")
    if length:
        try:
            parsed_length = int(length)
            if parsed_length < 0:
                raise ValueError
            if parsed_length > max_bytes:
                raise ProviderUnavailable("The external response is too large.")
        except (TypeError, ValueError) as exc:
            raise ProviderUnavailable("The external response length is invalid.") from exc

    # A requests response created with stream=True must not be read through
    # `.content` before this check: that property downloads the whole body.
    # Buffer at most max_bytes and then expose the buffered body to adapters.
    iter_content = getattr(response, "iter_content", None)
    if callable(iter_content) and not getattr(response, "_content_consumed", False):
        chunks = []
        total = 0
        try:
            for chunk in iter_content(chunk_size=65_536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ProviderUnavailable("The external response is too large.")
                chunks.append(bytes(chunk))
        except ProviderUnavailable:
            raise
        except (requests.RequestException, OSError, ValueError) as exc:
            raise ProviderUnavailable("The external response could not be read safely.") from exc
        content = b"".join(chunks)
        try:
            response._content = content
            response._content_consumed = True
        except (AttributeError, TypeError):
            # Simple test transports may expose a read-only content property;
            # their already-bounded content is checked below instead.
            pass
    content = getattr(response, "content", b"")
    if content and len(content) > max_bytes:
        raise ProviderUnavailable("The external response is too large.")
    return response
