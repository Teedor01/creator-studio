from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from ..errors import ValidationProblem

_PATH = re.compile(r"^/api/[A-Za-z0-9_\-]{3,128}/v1$")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def normalize_base_url(raw: str, *, allowed_hosts: set[str], allow_insecure: bool) -> str:
    text = (raw or "").strip().rstrip("/")
    bad = lambda msg: ValidationProblem(msg, field="base_url", code="invalid_base_url",  # noqa: E731
                                        hint="Copy the Base URL from your Crynux AS dashboard. It looks like https://api.crynux-as.xyz/api/<endpoint_token>/v1")
    if not text:
        raise bad("Enter your project's Base URL.")
    if len(text) > 300 or any(c.isspace() or ord(c) < 32 for c in text):
        raise bad("The Base URL is not valid.")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise bad("The Base URL is not valid.") from None
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "http") or not host:
        raise bad("The Base URL must start with https://")
    if parts.scheme == "http" and not allow_insecure:
        raise bad("The Base URL must use https://")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise bad("The Base URL must not contain credentials, a query string or a fragment.")
    permitted = set(allowed_hosts) | (_LOOPBACK if allow_insecure else set())
    if host not in permitted:
        raise bad("This host is not an allowed Crynux host. Use the Base URL shown in your Crynux AS dashboard.")
    if not allow_insecure:
        if port not in (None, 443):
            raise bad("The Base URL must not specify a custom port.")
        try:
            ipaddress.ip_address(host)
            raise bad("The Base URL must use a host name, not an IP address.")
        except ValueError:
            pass
    if not _PATH.match(parts.path):
        raise bad("The Base URL must end in /api/<endpoint_token>/v1")
    netloc = host if port is None else f"{host}:{port}"
    return f"{parts.scheme}://{netloc}{parts.path}"


def is_safe_result_url(url: str, *, allow_insecure: bool) -> bool:
    """A result-download URL returned by Crynux is only fetched if it is https and not an internal address."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if not host or parts.username or parts.password:
        return False
    if parts.scheme != "https" and not (allow_insecure and parts.scheme == "http"):
        return False
    if allow_insecure:
        return True
    if host in _LOOPBACK or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
