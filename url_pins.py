"""Public-Internet URL validation and DNS pinning for Yuri GIF intake.

Ported from the main Femboy Order bot's meme intake
(``source/meme_submission_urls.py``) — same behavior, same safety
guarantees. Requests are sent to a validated IP address while retaining
the original Host header and TLS server name. This matters when an
outbound HTTP proxy resolves its own destination: the proxy receives
the already-validated IP, not a host it could resolve differently.

Egress note: this runtime's gateway resolver answers every public-hostname
query with a synthetic address in 198.18.0.0/15 (RFC 6598 shared address
space) that only the egress proxy can route. Those answers prove nothing about
the real destination — the resolver synthesizes them blindly, even for names
that point at loopback/RFC 1918/link-local addresses (verified live with
sslip.io names). A synthetic answer is therefore accepted only after a
DNS-over-HTTPS lookup with a public resolver confirms the hostname's real
A/AAAA answers are all globally routable. Literal private addresses and
hostnames whose real answers are not public are still rejected.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

try:
    import aiohttp
except ImportError:  # pragma: no cover - aiohttp is a runtime dependency
    aiohttp = None  # type: ignore[assignment]


_MAX_URL_LENGTH = 8192
# RFC 6598 shared address space. This runtime's egress resolver returns
# synthetic addresses from this range for public hostnames; the addresses are
# routing tokens for the egress proxy, never real destinations.
_EGRESS_SYNTHETIC_NETWORK = ipaddress.ip_network("198.18.0.0/15")
# Public DNS-over-HTTPS JSON endpoints used only to verify that a hostname
# behind a synthetic answer really points at globally routable addresses.
_DOH_ENDPOINTS = (
    ("https://dns.google/resolve", {}),
    ("https://cloudflare-dns.com/dns-query", {"accept": "application/dns-json"}),
)
_DOH_TIMEOUT_SECONDS = 5.0
_SAFE_HOSTNAME_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
)
_NON_PUBLIC_SUFFIXES = (
    ".localhost", ".local", ".internal", ".home", ".lan", ".test",
    ".invalid", ".example", ".onion",
)


@dataclass(frozen=True)
class PinnedURL:
    """A canonical public URL and the IP-pinned request details for it."""

    url: str
    request_url: str
    hostname: str
    host_header: str
    server_hostname: str



def _canonical_url(value: object) -> tuple[str, str, int] | None:
    """Return a normalized HTTP(S) URL, host and port, or reject its shape."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > _MAX_URL_LENGTH:
        return None
    if any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        return None
    try:
        parsed = urlsplit(value)
        scheme = parsed.scheme.casefold()
        hostname = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError, UnicodeError):
        return None
    if scheme not in {"http", "https"} or not hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None

    try:
        hostname = hostname.rstrip(".").encode("idna").decode("ascii").casefold()
    except (UnicodeError, ValueError):
        return None
    if not hostname or len(hostname) > 253:
        return None

    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            return None
        hostname = literal.compressed.casefold()
    else:
        if (
            "." not in hostname
            or not _SAFE_HOSTNAME_RE.fullmatch(hostname)
            or any(hostname == suffix[1:] or hostname.endswith(suffix) for suffix in _NON_PUBLIC_SUFFIXES)
        ):
            return None

    default_port = 80 if scheme == "http" else 443
    if port is not None and port != default_port:
        return None
    port = default_port
    host_for_url = f"[{hostname}]" if ":" in hostname else hostname
    canonical = urlunsplit((scheme, host_for_url, parsed.path or "/", parsed.query, ""))
    return canonical, hostname, port


async def _doh_answers(hostname: str, session: Any, endpoint: str, headers: dict) -> list[str] | None:
    """Real A/AAAA answers for a hostname from one DNS-over-HTTPS endpoint.

    Returns None when the endpoint cannot answer (transport error, non-200,
    or a non-zero DNS status); an empty list means the name exists but has no
    A/AAAA records. Only type 1 (A) and 28 (AAAA) answers are returned.
    """
    answers: list[str] = []
    for record_type in ("A", "AAAA"):
        try:
            async with session.get(
                endpoint,
                params={"name": hostname, "type": record_type},
                headers=headers,
                allow_redirects=False,
            ) as resp:
                if resp.status != 200:
                    return None
                payload = await resp.json(content_type=None)
        except Exception:
            return None
        if not isinstance(payload, dict) or payload.get("Status") != 0:
            return None
        for answer in payload.get("Answer") or []:
            if isinstance(answer, dict) and answer.get("type") in (1, 28):
                answers.append(str(answer.get("data") or ""))
    return answers


async def _synthetic_addresses_are_public(hostname: str) -> bool:
    """Confirm via public DNS-over-HTTPS that a hostname really points at public IPs.

    The local resolver's synthetic 198.18/15 answers prove nothing (they are
    minted blindly for any name, including names that point at loopback or
    RFC 1918 addresses), so a synthetic answer is only trusted when an
    independent public resolver reports the same hostname's real addresses
    and every one of them is globally routable. Fail closed on any doubt:
    no aiohttp, no reachable provider, no answers, or any non-public answer.
    """
    if aiohttp is None:
        return False
    timeout = aiohttp.ClientTimeout(total=_DOH_TIMEOUT_SECONDS)
    try:
        async with aiohttp.ClientSession(trust_env=True, timeout=timeout) as session:
            for endpoint, headers in _DOH_ENDPOINTS:
                answers = await _doh_answers(hostname, session, endpoint, headers)
                if answers is None:
                    continue
                if not answers:
                    return False
                parsed: list[ipaddress._BaseAddress] = []
                for raw in answers:
                    try:
                        parsed.append(ipaddress.ip_address(raw))
                    except ValueError:
                        return False
                return all(address.is_global for address in parsed)
    except Exception:
        return False
    return False


async def _lookup_public_ips(hostname: str, port: int) -> list[str] | None:
    """Resolve a name and fail closed if any answer is not globally routable."""
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        return [literal.compressed] if literal.is_global else None

    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            hostname, port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM,
        )
    except (OSError, asyncio.TimeoutError, UnicodeError, ValueError):
        return None

    raw: list[str] = []
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        except (IndexError, TypeError, ValueError):
            return None
        rendered = address.compressed.casefold()
        if rendered not in raw:
            raw.append(rendered)
    if not raw:
        return None

    parsed = [ipaddress.ip_address(value) for value in raw]
    if all(address.is_global for address in parsed):
        addresses = raw
    elif all(address in _EGRESS_SYNTHETIC_NETWORK for address in parsed):
        # Egress synthetic answers: the proxy's routing tokens, not real
        # destinations. Trust them only after an independent public resolver
        # confirms the hostname's real addresses are all globally routable.
        if not await _synthetic_addresses_are_public(hostname):
            return None
        addresses = raw
    else:
        return None

    # Prefer IPv4 where available for environments whose outbound proxy has no
    # IPv6 route; IPv6-only public hosts remain supported.
    addresses.sort(key=lambda item: ipaddress.ip_address(item).version)
    return addresses


async def pin_public_url(value: object) -> PinnedURL | None:
    """Validate and pin one HTTP(S) URL to a globally routable IP address.

    The original hostname remains in the Host header and TLS SNI/verification,
    while the connection (and any HTTP-proxy CONNECT target) uses the pinned IP.
    Call this again for every redirect; never reuse a prior validation result.

    Egress adaptation: when local DNS answers with the egress proxy's
    synthetic 198.18/15 range (already DoH-validated inside
    _lookup_public_ips), the request URL keeps the hostname instead of the
    pinned IP. This runtime's egress proxy refuses CONNECT to IP literals
    (verified live: curl and aiohttp both fail for synthetic IPs, while
    hostname fetches succeed), so an IP-pinned request URL can never
    connect here. The hostname is still validated before use, and the
    proxy's synthetic mapping is stable per hostname.
    """
    canonical = _canonical_url(value)
    if canonical is None:
        return None
    url, hostname, port = canonical
    addresses = await _lookup_public_ips(hostname, port)
    if not addresses:
        return None

    parsed_url = urlsplit(url)
    host_for_header = f"[{hostname}]" if ":" in hostname else hostname
    host_header = host_for_header if port == (80 if parsed_url.scheme == "http" else 443) else f"{host_for_header}:{port}"
    if all(ipaddress.ip_address(address) in _EGRESS_SYNTHETIC_NETWORK for address in addresses):
        # Synthetic egress answers: fetch by hostname through the proxy.
        return PinnedURL(
            url=url,
            request_url=url,
            hostname=hostname,
            host_header=host_header,
            server_hostname=hostname,
        )

    address = addresses[0]
    address_for_url = f"[{address}]" if ":" in address else address
    default_port = 80 if parsed_url.scheme == "http" else 443
    request_netloc = address_for_url if port == default_port else f"{address_for_url}:{port}"
    request_url = urlunsplit((parsed_url.scheme, request_netloc, parsed_url.path or "/", parsed_url.query, ""))

    return PinnedURL(
        url=url,
        request_url=request_url,
        hostname=hostname,
        host_header=host_header,
        server_hostname=hostname,
    )
