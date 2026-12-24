# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Tests for hsync_common.tls_context — the shared client TLS policies."""

from __future__ import annotations

import socket
import ssl
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.x509.oid import NameOID

from hsync_common.ssl_utils import create_service_identity
from hsync_common.tls_context import (
    disable_certificate_verification,
    fetch_peer_certificate,
    pinned_ssl_context,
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


class TestPinnedSslContext:
    def _identity(self, tmp_path, name="localhost"):
        return create_service_identity(
            tmp_path / f"{name}.crt",
            tmp_path / f"{name}.key",
            subject_attrs=[x509.NameAttribute(NameOID.COMMON_NAME, name)],
            san_list=[x509.DNSName(name)],
            validity_days=1,
            cert_mode=0o600,
        )

    def test_requires_certificate_without_hostname_check(self, tmp_path):
        identity = self._identity(tmp_path)
        pem = Path(identity.cert_file).read_text(encoding="ascii")
        context = pinned_ssl_context(pem)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is False

    @staticmethod
    def _handshake(client_context, server_context):
        c_in, c_out = ssl.MemoryBIO(), ssl.MemoryBIO()
        s_in, s_out = ssl.MemoryBIO(), ssl.MemoryBIO()
        client = client_context.wrap_bio(c_in, c_out, server_hostname="localhost")
        server = server_context.wrap_bio(s_in, s_out, server_side=True)
        pending = [client, server]
        for _ in range(20):
            for side, tx, peer_rx in ((client, c_out, s_in), (server, s_out, c_in)):
                if side not in pending:
                    continue
                try:
                    side.do_handshake()
                    pending.remove(side)
                except ssl.SSLWantReadError:
                    pass
                peer_rx.write(tx.read())
            if not pending:
                return

    def _server_context(self, identity):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(identity.cert_file, identity.key_file)
        return context

    def test_accepts_the_pinned_certificate(self, tmp_path):
        identity = self._identity(tmp_path)
        pem = Path(identity.cert_file).read_text(encoding="ascii")
        self._handshake(pinned_ssl_context(pem), self._server_context(identity))

    def test_rejects_any_other_certificate(self, tmp_path):
        pinned = self._identity(tmp_path, "pinned")
        other = self._identity(tmp_path, "other")
        pem = Path(pinned.cert_file).read_text(encoding="ascii")
        with pytest.raises(ssl.SSLCertVerificationError):
            self._handshake(pinned_ssl_context(pem), self._server_context(other))

    def test_invalid_pem_raises(self):
        with pytest.raises(ssl.SSLError):
            pinned_ssl_context("not a certificate")
