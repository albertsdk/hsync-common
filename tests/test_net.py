"""Tests for hsync_common.net (peer-address normalization)."""

from hsync_common.net import normalize_peer_ip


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
