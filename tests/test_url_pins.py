"""Tests for URL canonicalization (the pure, offline part of url_pins).

Live DNS/DoH lookups are not tested here — they need the network.
"""
from __future__ import annotations

from url_pins import _canonical_url


def test_valid_https_url() -> None:
    result = _canonical_url("https://cdn.example.com/yuri/a.gif")
    assert result is not None
    url, hostname, port = result
    assert url == "https://cdn.example.com/yuri/a.gif"
    assert hostname == "cdn.example.com"
    assert port == 443


def test_http_default_port() -> None:
    result = _canonical_url("http://example.com/a.png")
    assert result is not None
    assert result[2] == 80


def test_non_default_port_rejected() -> None:
    assert _canonical_url("http://example.com:8080/a.png") is None
    assert _canonical_url("https://example.com:8443/a.png") is None


def test_non_http_scheme_rejected() -> None:
    assert _canonical_url("ftp://example.com/a.gif") is None
    assert _canonical_url("data:image/gif;base64,AAAA") is None


def test_userinfo_rejected() -> None:
    assert _canonical_url("https://user:pass@example.com/a.gif") is None


def test_private_literal_ips_rejected() -> None:
    assert _canonical_url("https://127.0.0.1/a.gif") is None
    assert _canonical_url("https://10.0.0.5/a.gif") is None
    assert _canonical_url("https://192.168.1.1/a.gif") is None
    assert _canonical_url("https://[::1]/a.gif") is None


def test_public_literal_ip_accepted() -> None:
    result = _canonical_url("https://8.8.8.8/a.gif")
    assert result is not None
    assert result[1] == "8.8.8.8"


def test_localhost_and_bare_names_rejected() -> None:
    assert _canonical_url("https://localhost/a.gif") is None
    assert _canonical_url("https://example/a.gif") is None
    assert _canonical_url("https://foo.local/a.gif") is None
    assert _canonical_url("https://foo.onion/a.gif") is None


def test_hostname_is_normalized() -> None:
    result = _canonical_url("https://EXAMPLE.COM/Path/To.GIF")
    assert result is not None
    assert result[1] == "example.com"
    assert result[0] == "https://example.com/Path/To.GIF"


def test_garbage_rejected() -> None:
    assert _canonical_url("not a url") is None
    assert _canonical_url("") is None
    assert _canonical_url(None) is None
    assert _canonical_url("https://example.com/a b.gif") is None
