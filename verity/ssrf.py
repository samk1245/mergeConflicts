"""URL normalization and SSRF protection.

Every URL (including every redirect hop) must pass `validate_url` before any request is made.
Known limitation: DNS is resolved separately from the connection, so a DNS-rebinding attacker with a
very low TTL could in theory win a race. Run VERITY behind an egress firewall for defence in depth.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from typing import Awaitable, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .config import Settings

Resolver = Callable[[str, int], Awaitable[list]]

BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa", ".corp", ".intranet")
_TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|msclkid|mc_cid|mc_eid|igshid|ref_src|_ga|yclid)$", re.I)
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


class UnsafeURL(ValueError):
    def __init__(self, message: str, code: str = "unsafe_url"):
        super().__init__(message)
        self.code = code


def normalize_url(url: str) -> str:
    """Canonical form used both as cache key and as the fetched URL."""
    if not isinstance(url, str):
        raise UnsafeURL("URL must be a string")
    url = url.strip()
    if not url or len(url) > 2048:
        raise UnsafeURL("URL is empty or too long")
    if any(ord(c) < 0x21 or ord(c) == 0x7F for c in url):
        raise UnsafeURL("URL contains whitespace or control characters")
    if not _SCHEME.match(url):
        if url.startswith("//"):
            url = "https:" + url
        elif ":" not in url.split("/")[0]:
            url = "https://" + url
        else:
            raise UnsafeURL("Only http and https URLs are allowed")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise UnsafeURL("Only http and https URLs are allowed")
    if parts.username or parts.password:
        raise UnsafeURL("Credentials in URLs are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UnsafeURL("URL has no host")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeURL("Invalid port") from None
    try:
        host_idna = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise UnsafeURL("Invalid host name") from None
    host_idna = host_idna.lower()
    scheme = parts.scheme.lower()
    if ":" in host_idna:  # IPv6 literal
        host_idna = f"[{host_idna}]"
    netloc = host_idna
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc += f":{port}"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)))
    return urlunsplit((scheme, netloc, parts.path or "/", query, ""))


def is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        elif addr in ipaddress.ip_network("64:ff9b::/96"):
            addr = ipaddress.IPv4Address(addr.packed[-4:])
        elif addr.sixtofour:
            addr = addr.sixtofour
    return bool(addr.is_global) and not addr.is_multicast


async def default_resolver(host: str, port: int) -> list:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    return sorted({i[4][0] for i in infos})


async def validate_url(url: str, settings: Settings, resolver: Resolver | None = None) -> str:
    """Normalize and verify that the URL only points to public hosts. Returns the normalized URL."""
    norm = normalize_url(url)
    if settings.allow_private_network:
        return norm
    parts = urlsplit(norm)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if host == "localhost" or host.endswith(BLOCKED_HOST_SUFFIXES) or "." not in host and ":" not in host:
        raise UnsafeURL(f"Host '{host}' is not a public internet host")
    try:
        ipaddress.ip_address(host)
        addrs = [host]
    except ValueError:
        addrs = await (resolver or default_resolver)(host, port)
        if not addrs:
            raise UnsafeURL(f"Host '{host}' could not be resolved", code="dns_error")
    bad = [a for a in addrs if not is_public_ip(a)]
    if bad:
        raise UnsafeURL(f"Host '{host}' resolves to a non-public address ({bad[0]})")
    return norm
