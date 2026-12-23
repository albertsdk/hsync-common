# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Lightweight client TLS contexts (stdlib ``ssl`` only).

Most helpers disable chain/hostname verification for the TOFU/pinning model
(the caller establishes trust on the same connection: a pinned certificate
fingerprint, or an explicit ``--insecure`` opt-in). They live in their own
stdlib-only module — separate from :mod:`hsync_common.ssl_utils`, which imports
``cryptography`` — so a consumer on a startup fast path (the CLI) can build an
unverified context without pulling the certificate toolkit.
"""

from __future__ import annotations

import os
import socket
import ssl

__all__ = [
    "disable_certificate_verification",
    "fetch_peer_certificate",
    "pinned_ssl_context",
    "unverified_ssl_context",
    "verified_ssl_context",
]


def disable_certificate_verification(context: ssl.SSLContext) -> ssl.SSLContext:
    """Turn off chain and hostname verification on *context*.

    Trust must then be established by the caller on the *same* connection. The
    assignment order matters: ``PROTOCOL_TLS_CLIENT`` sets
    ``check_hostname=True``, so setting ``verify_mode`` first raises.
    """
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def unverified_ssl_context() -> ssl.SSLContext:
    """A default client context with chain/hostname verification disabled."""
    return disable_certificate_verification(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))


def verified_ssl_context(ca_cert: str | os.PathLike[str] | None = None) -> ssl.SSLContext:
    """A client context with chain/hostname verification ON (the "chain" policy).

    The anchor is the system CA bundle, or *ca_cert* as an explicit PEM anchor
    when given (a self-signed deployment). One definition of "trust the chain",
    shared by the client's server probe/WSS connect and the desktop's probes, so
    the CA policy cannot drift between them.

    The caller owns the surrounding policy: whether the file exists, and how a
    missing/unreadable anchor surfaces — :func:`ssl.create_default_context`
    raises ``OSError``/``ssl.SSLError``, which this helper does **not** swallow.
    """
    if ca_cert:
        return ssl.create_default_context(cafile=str(ca_cert))
    return ssl.create_default_context()


def pinned_ssl_context(pem: str) -> ssl.SSLContext:
    """A client context that trusts exactly *pem* as its only anchor.

    The peer must present that certificate (chain verification is ON against the
    single anchor); the hostname is not checked, as the certificate is pinned
    rather than issued for a name. Lets a caller send a secret (an API key) only
    to the pinned server. Raises ``ssl.SSLError`` when *pem* is not a valid PEM.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=pem)
    return context


def fetch_peer_certificate(
    host: str,
    port: int,
    context: ssl.SSLContext,
    timeout: float,
) -> bytes | None:
    """Return the DER certificate *host*:*port* presents, without trusting it.

    One handshake, one SNI hostname, one timeout source for every probe; the
    context decides verification (pass :func:`unverified_ssl_context` for a
    TOFU/pinning probe). The underlying ``OSError``/``ssl.SSLError`` propagates
    so each caller keeps its own fallback (for example the client's chain probe
    falls back to an unverified probe on ``SSLCertVerificationError``).

    Consumers: ``hsync-client`` (``server_trust`` server probes) and
    ``hsync-desktop`` (wizard/settings server probes).
    """
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            return tls.getpeercert(binary_form=True)
