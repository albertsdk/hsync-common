# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.tls_context — the shared client TLS policies."""

from __future__ import annotations

import socket
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.x509.oid import NameOID

from hsync_common.ssl_utils import create_service_identity
from hsync_common.tls_context import (
    disable_certificate_verification,
    fetch_peer_certificate,
    unverified_ssl_context,
    verified_ssl_context,
)


class TestUnverified:
    def test_disables_chain_and_hostname(self):
        context = unverified_ssl_context()
        assert context.verify_mode == ssl.CERT_NONE
        assert context.check_hostname is False

    def test_disable_certificate_verification_returns_the_same_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        assert disable_certificate_verification(context) is context


class TestVerified:
    def test_default_uses_the_system_ca(self):
        context = verified_ssl_context()
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_a_missing_anchor_raises_for_the_caller(self):
        # The helper does not swallow: the caller keeps its own error policy for
        # a missing/unreadable CA file.
        with pytest.raises((OSError, ssl.SSLError)):
            verified_ssl_context("/nonexistent/ca.pem")


class TestFetchPeerCertificate:
    def test_returns_the_certificate_the_peer_presents(self, tmp_path):
        identity = create_service_identity(
            tmp_path / "server.crt",
            tmp_path / "server.key",
            subject_attrs=[x509.NameAttribute(NameOID.COMMON_NAME, "localhost")],
            san_list=[x509.DNSName("localhost")],
            validity_days=1,
            cert_mode=0o600,
        )
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(identity.cert_file, identity.key_file)

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        port = listener.getsockname()[1]

        def _serve() -> None:
            try:
                connection, _ = listener.accept()
                with server_context.wrap_socket(connection, server_side=True) as tls:
                    tls.recv(1)
            except (OSError, ssl.SSLError):
                pass

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()
        try:
            der = fetch_peer_certificate("127.0.0.1", port, unverified_ssl_context(), timeout=5.0)
        finally:
            thread.join(timeout=5)
            listener.close()

        expected = ssl.PEM_cert_to_DER_cert(identity.cert_pem.decode("ascii"))
        assert der == expected

    def test_propagates_connection_errors(self, monkeypatch):
        def boom(*args, **kwargs):
            raise OSError("connection refused")

        monkeypatch.setattr("hsync_common.tls_context.socket.create_connection", boom)
        with pytest.raises(OSError, match="connection refused"):
            fetch_peer_certificate("h", 443, unverified_ssl_context(), timeout=1.0)
