"""Tests for hsync_common.net (peer-address normalization)."""

import pytest

from hsync_common.net import (
    is_loopback_host,
    normalize_peer_ip,
    parse_ip_literal,
    source_budget_key,
)


def test_normalize_peer_ip_maps_ipv4_mapped_and_keeps_the_rest():
    assert normalize_peer_ip("::ffff:192.168.1.5") == "192.168.1.5"
    assert normalize_peer_ip("192.168.1.5") == "192.168.1.5"
    assert normalize_peer_ip("fd00::1") == "fd00::1"
    assert normalize_peer_ip("host.example") == "host.example"
    assert normalize_peer_ip("") == ""


def test_normalize_peer_ip_ignores_a_scope_suffix():
    """A link-local address carries ``%iface``; the mapped form still wins."""
    assert normalize_peer_ip("::ffff:10.0.0.7%eth0") == "10.0.0.7"
    assert normalize_peer_ip("fe80::1%eth0") == "fe80::1%eth0"


def test_is_loopback_host_accepts_localhost_and_loopback_literals():
    for host in ("localhost", "LOCALHOST", " 127.0.0.1 ", "127.5.5.5", "::1", "[::1]", "::1%lo"):
        assert is_loopback_host(host) is True, host


def test_is_loopback_host_rejects_wildcards_hostnames_and_empty():
    for host in ("0.0.0.0", "::", "192.168.1.5", "example.test", ""):
        assert is_loopback_host(host) is False, host


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
        ("fe80::1%eth0", "fe80::/64"),
        ("unknown", "unknown"),
        ("", ""),
    ],
)
def test_source_budget_key_is_the_ipv4_address_or_the_ipv6_slash_64(value, key):
    assert source_budget_key(value) == key


def test_source_budget_key_separates_neighbouring_ipv6_networks():
    assert source_budget_key("2001:db8:1:2::1") != source_budget_key("2001:db8:1:3::1")


def test_source_budget_key_cache_is_bounded():
    """Many distinct sources only evict: the memo cannot grow without bound."""
    source_budget_key.cache_clear()
    for i in range(5000):
        source_budget_key(f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}")

    info = source_budget_key.cache_info()
    assert info.maxsize == 4096
    assert info.currsize == 4096
    assert source_budget_key("2001:db8:1:2::9") == "2001:db8:1:2::/64"


def test_parse_ip_literal_ignores_the_scope_and_refuses_the_rest():
    assert str(parse_ip_literal("10.0.0.7")) == "10.0.0.7"
    assert str(parse_ip_literal("fe80::1%eth0")) == "fe80::1"
    for value in ("", "host.example", "1.2.3.4.5", "[::1]"):
        assert parse_ip_literal(value) is None, value
