"""Tests for hsync_common.net (peer-address normalization)."""

from hsync_common.net import is_loopback_host, normalize_peer_ip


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
