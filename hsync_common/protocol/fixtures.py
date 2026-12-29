# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Golden protocol fixtures shared across every HSYNC component.

These are canonical, deterministic examples of each on-the-wire message, built
*from the Python source of truth* — the handshake builders and the shared
event/file models — never hand-written. They are committed under
``protocol/fixtures/`` and consumed as cross-language test inputs: the Android
contract test asserts that its own builders/DTOs reproduce the very same bytes,
so a drift on either side fails a test instead of breaking a device in the field.

Regenerate the committed snapshots with ``scripts/export_protocol_schemas.py``;
the matching drift-check test guards them against silent divergence.
"""

from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
from typing import Any

from hsync_common.clock import parse_ntp_targets
from hsync_common.delta import find_matches, signatures_for_data
from hsync_common.device_name import (
    DEVICE_NAME_MAX_LENGTH,
    is_valid_device_name,
    sanitize_device_name,
)
from hsync_common.models.arbitration import conflicted_copy_name
from hsync_common.models.delta import DeltaApplyMetadata, DeltaInstructions
from hsync_common.models.dir import Dir
from hsync_common.models.event import Event, EventName
from hsync_common.models.file import File
from hsync_common.models.presence import (
    ActivityState,
    Backlog,
    ConnectionState,
    DevicePresence,
    GroupPresence,
    InventoryState,
)
from hsync_common.models.tombstone import TombstoneEntry, tombstone_merge_decision
from hsync_common.models.trash import build_trash_contract
from hsync_common.models.version import VersionInfo, resolve_three_way
from hsync_common.protocol.stream_reads import (
    StreamClosedFrame,
    StreamManifest,
    StreamOpenFrame,
    StreamProgressFrame,
)
from hsync_common.protocol.stream_sessions import (
    STREAM_BLOCK_SIZE,
    STREAM_LEASE_S,
    STREAM_MAX_WRITE_BYTES,
    StreamCommitRequest,
    StreamOpenRequest,
    StreamOpenResponse,
    StreamProgressResponse,
)
from hsync_common.stun import (
    binding_response,
    build_binding_request,
    is_binding_request,
    parse_binding_response,
)

from .handshake import (
    PROTOCOL_VERSION_P2P,
    Capability,
    build_p2p_auth,
    build_p2p_auth_failed,
    build_p2p_auth_ok,
    build_p2p_auth_required,
    build_p2p_group_presence,
    build_p2p_hello,
    build_p2p_presence_bootstrap,
    build_ws_auth_error,
    build_ws_auth_ok,
    build_ws_auth_request,
    build_ws_presence,
)
from .p2p import ElectionCandidate, elect_master
from .pairing import evaluate_pin, p2p_write_requires_key
from .peer_auth import (
    ElectionState,
    PeerAuthTranscript,
    build_challenge_request,
    build_challenge_response,
    build_session_request,
    build_session_response,
    client_proof,
    server_proof,
)
from .peer_download import (
    P2PInventoryDeleteEntry,
    P2PInventoryUpsertEntry,
    P2PSourceCandidate,
    P2PSourceFile,
    P2PSourcesResponseFile,
    build_p2p_inventory_ack,
    build_p2p_inventory_frame,
    build_p2p_sources_request,
    build_p2p_sources_response,
)
from .rdv_fixtures import FIXTURE_ADV_KEY, REGISTER_ADVERTISEMENT, build_rdv_fixtures
from .rdv_tokens import advertisement_mac, derive_bucket_token
from .relay_tunnel import (
    SUBSTREAM_CLOSE,
    SUBSTREAM_DATA,
    SUBSTREAM_HEADER,
    SUBSTREAM_MAX_PAYLOAD,
    SUBSTREAM_PING,
    encode_substream,
)
from .tls_trust import TrustPolicy, evaluate_tls_trust, resolve_auto_policy
from .transfer_progress import build_p2p_file_progress

__all__ = ["FIXTURE_APP_VERSION", "FIXTURE_TOKEN", "build_fixtures"]

# Deterministic placeholders used across every fixture so the committed bytes
# stay stable. The token is an obvious non-secret sample, never a real value.
FIXTURE_TOKEN = "example-api-token"
FIXTURE_APP_VERSION = "1.0.0"
# Non-ASCII on purpose: a device name is free text.
_FIXTURE_LABEL = "Mario\u2019s caff\u00e8 PC"

# Fixed capability advertised by the sample client/server (kept minimal so the
# fixture exercises a non-empty list without coupling to the full registry).
_FIXTURE_CAPS = frozenset({Capability.compression})
_FIXTURE_P2P_CAPS = frozenset(
    {Capability.compression, Capability.publishes_index, Capability.peer_download}
)

# Stable timestamps for the sample file event (Unix seconds, UTC).
_FIXTURE_CTIME = 1_700_000_000
_FIXTURE_MTIME = 1_700_000_500
_FIXTURE_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_FIXTURE_CERT_FP = "0123456789abcdef" * 4


def _file_event() -> dict[str, Any]:
    """Serialized ``added`` file event built from the shared Event/File models."""
    event = Event(
        cid="TestClientX1234567890",
        localpath="/data",
        bucket="bucket-1",
        name=EventName.added,
        src=File(
            filepath="/data/docs/report.txt",
            ctime=_FIXTURE_CTIME,
            mtime=_FIXTURE_MTIME,
            size=42,
            sha256sum=_FIXTURE_SHA256,
            permissions="644",
            version=VersionInfo(
                vclock={"TestClientX1234567890": 3},
                version_id="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
                origin_cid="TestClientX1234567890",
                ts=_FIXTURE_MTIME,
                corrected_mtime=_FIXTURE_MTIME,
            ),
        ),
    )
    return dict(event.to_dict())


def _dir_delete_event() -> dict[str, Any]:
    """Serialized recursive directory ``deleted`` event with its file list."""
    event = Event(
        cid="TestClientX1234567890",
        localpath="/data",
        bucket="bucket-1",
        name=EventName.deleted,
        src=Dir(
            path="/data/docs",
            permissions=None,
            recursive=True,
            files=[
                File(
                    filepath="docs/report.txt",
                    sha256sum=_FIXTURE_SHA256,
                    version=VersionInfo(
                        vclock={"TestClientX1234567890": 3},
                        version_id="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6",
                        origin_cid="TestClientX1234567890",
                        ts=_FIXTURE_MTIME,
                        corrected_mtime=_FIXTURE_MTIME,
                    ),
                ),
                File(filepath="docs/latest", sha256sum=None),
            ],
        ),
    )
    return dict(event.to_dict())


def _p2p_txt_record() -> dict[str, Any]:
    """Sample mDNS/TXT record: all values are strings (mDNS encoding)."""
    return {
        "cid": "TestClientX1234567890",
        "bucket": "bucket-1",
        "version": FIXTURE_APP_VERSION,
        "protocol": PROTOCOL_VERSION_P2P,
        "sync_direction": "bidirectional",
        "compression": "true",
        "delta": "true",
        "https": "true",
        "cert_fp": _FIXTURE_CERT_FP,
        "peer_download": "true",
        "server_ready": "true",
        "epoch": "3",
        "inbound": "true",
        "heartbeat": "7",
    }


def _p2p_txt_seeder_record() -> dict[str, Any]:
    """Sample bound slave seeder: endpoint material is present without mastership."""
    return {
        "cid": "TestClientA1234567890",
        "bucket": "bucket-1",
        "version": FIXTURE_APP_VERSION,
        "protocol": PROTOCOL_VERSION_P2P,
        "sync_direction": "download-only",
        "https": "true",
        "cert_fp": _FIXTURE_CERT_FP,
        "peer_download": "true",
        "epoch": "4",
        "inbound": "true",
        "heartbeat": "8",
    }


def _p2p_sources_request() -> dict[str, Any]:
    """Canonical one-file batch source lookup request."""
    return dict(
        build_p2p_sources_request(
            cid="TestClientX1234567890",
            files=[P2PSourceFile(path="docs/report.bin", sha256=_FIXTURE_SHA256)],
        )
    )


def _p2p_sources_response() -> dict[str, Any]:
    """Canonical source lookup response with one exact-hash seeder."""
    source = P2PSourceCandidate(
        cid="TestClientA1234567890",
        download_url="https://192.0.2.10:8443/api/v1/buckets/bucket-1/files/download",
        cert_fp=_FIXTURE_CERT_FP,
        compression=True,
        serve_slots=2,
    )
    return dict(
        build_p2p_sources_response(
            files=[
                P2PSourcesResponseFile(
                    path="docs/report.bin",
                    sha256=_FIXTURE_SHA256,
                    sources=[source],
                )
            ]
        )
    )


def _p2p_file_progress() -> dict[str, Any]:
    """The master's report for a file a peer is part-way through uploading."""
    return dict(
        build_p2p_file_progress(
            file="docs/report.bin",
            transferred=1_048_576,
            total=4_194_304,
            transfer_id="fixture-transfer",
        )
    )


def _p2p_inventory_snapshot() -> dict[str, Any]:
    """Terminal snapshot containing one serveable regular file."""
    entry = P2PInventoryUpsertEntry(path="docs/report.bin", sha256=_FIXTURE_SHA256, size=42)
    return dict(
        build_p2p_inventory_frame(gen=1, seq=0, mode="snapshot", more=False, entries=[entry])
    )


def _p2p_inventory_empty_snapshot() -> dict[str, Any]:
    """An empty inventory is represented by one terminal snapshot frame."""
    return dict(build_p2p_inventory_frame(gen=2, seq=0, mode="snapshot", more=False, entries=[]))


def _p2p_inventory_delta_upsert() -> dict[str, Any]:
    """Independent delta transaction adding or replacing one file identity."""
    entry = P2PInventoryUpsertEntry(path="media/video.bin", sha256=_FIXTURE_SHA256, size=1_048_576)
    return dict(build_p2p_inventory_frame(gen=1, seq=1, mode="delta", more=False, entries=[entry]))


def _p2p_inventory_delta_delete() -> dict[str, Any]:
    """Independent delta transaction deleting one inventory path."""
    entry = P2PInventoryDeleteEntry(path="docs/report.bin", deleted=True)
    return dict(build_p2p_inventory_frame(gen=1, seq=2, mode="delta", more=False, entries=[entry]))


# Cross-language master-election scenarios. Each scenario lists its candidates
# and the expected winning ``cid``; the expectation is *computed* from the shared
# algorithm (never hand-written), so the committed snapshot can only encode what
# hsync_common.protocol.p2p actually decides. Both the Python client tests and the
# Android parity test replay these exact inputs and must reach the same outcome.
_ELECTION_SCENARIOS: tuple[tuple[str, tuple[ElectionCandidate, ...]], ...] = (
    (
        "incumbent-server-ready-wins-over-prefer-master",
        (
            ElectionCandidate(cid="local", prefer_master=True),
            ElectionCandidate(cid="incumbent", server_ready=True),
        ),
    ),
    (
        "prefer-master-wins-over-plain-peer",
        (
            ElectionCandidate(cid="plain"),
            ElectionCandidate(cid="forced", prefer_master=True),
        ),
    ),
    (
        "bidirectional-preferred-over-upload-only",
        (
            ElectionCandidate(cid="aaa", sync_direction="upload-only"),
            ElectionCandidate(cid="bbb"),
        ),
    ),
    (
        # A partition heal leaves two serving incumbents: the newer mandate
        # keeps the role and the older one yields (ADR-0055).
        "newer-term-wins-between-serving-incumbents",
        (
            ElectionCandidate(cid="old", server_ready=True, epoch=2),
            ElectionCandidate(cid="new", server_ready=True, epoch=5),
        ),
    ),
    (
        # The term is part of the order, so a stale mandate cannot outrank a
        # newer one merely because its operator pinned it.
        "newer-term-outranks-a-preferred-stale-mandate",
        (
            ElectionCandidate(cid="pinned", prefer_master=True, epoch=1),
            ElectionCandidate(cid="fresh", epoch=2),
        ),
    ),
    (
        "lowest-cid-breaks-tie",
        (
            ElectionCandidate(cid="zzz"),
            ElectionCandidate(cid="aaa"),
        ),
    ),
    (
        "cold-start-with-no-incumbent-elects",
        (
            ElectionCandidate(cid="bbb"),
            ElectionCandidate(cid="aaa"),
        ),
    ),
    (
        "never-master-peer-excluded",
        (
            ElectionCandidate(cid="never", never_master=True),
            ElectionCandidate(cid="eligible"),
        ),
    ),
    (
        "all-never-master-no-master",
        (
            ElectionCandidate(cid="a", never_master=True),
            ElectionCandidate(cid="b", never_master=True),
        ),
    ),
    (
        "inbound-beats-relay-only",
        (
            ElectionCandidate(cid="relay-only"),
            ElectionCandidate(cid="reachable", inbound=True),
        ),
    ),
    (
        "inbound-beats-bidirectional",
        (
            ElectionCandidate(cid="relay-only", sync_direction="bidirectional"),
            ElectionCandidate(cid="reachable", inbound=True),
        ),
    ),
    (
        "prefer-master-beats-inbound",
        (
            ElectionCandidate(cid="forced", prefer_master=True),
            ElectionCandidate(cid="reachable", inbound=True),
        ),
    ),
)


def _election_scenarios() -> dict[str, Any]:
    """Serialized election scenarios with expectations computed from the source."""
    return {
        "scenarios": [
            {
                "name": name,
                "candidates": [asdict(c) for c in candidates],
                "expected_master": elect_master(candidates),
            }
            for name, candidates in _ELECTION_SCENARIOS
        ]
    }


# Cross-language TOFU pin-evaluation scenarios. Each lists the stored/observed
# fingerprints and the expected :class:`PinDecision`, *computed* from the shared
# ``evaluate_pin`` (never hand-written). Inputs deliberately mix ``:``/case forms
# so the parity test also covers fingerprint normalization on both sides. LAN
# transport is HTTPS-only, so a master always presents a fingerprint; a missing
# one is a contract violation (``evaluate_pin`` raises) rather than a scenario.
_PIN_SCENARIOS: tuple[tuple[str, str | None, str], ...] = (
    ("first-sighting-is-trusted", None, "AA:BB:CC:DD"),
    ("matching-pin-ignoring-format", "aabbccdd", "AA:BB:CC:DD"),
    ("changed-pin-is-refused", "aabbccdd", "ee:ff:00:11"),
)

# Cross-language LAN write-policy scenarios. ``expected_requires_key`` is computed
# from the shared ``p2p_write_requires_key`` so Python and Android agree that
# no-key mutation requires an explicit opt-in.
_WRITE_POLICY_SCENARIOS: tuple[tuple[str, str, bool], ...] = (
    ("bidirectional-requires-key", "bidirectional", False),
    ("upload-only-requires-key", "upload-only", False),
    ("download-only-no-key", "download-only", False),
    ("explicit-opt-in-bidirectional-no-key", "bidirectional", True),
    ("explicit-opt-in-upload-only-no-key", "upload-only", True),
)

# Full SHA-256 digests for the trust scenarios: the policy validates a
# fingerprint before comparing it, so a short sample would never match.
_TRUST_FP_A = "a" * 64
_TRUST_FP_A_COLON = ":".join(["AA"] * 32)
_TRUST_FP_B = "b" * 64

# Cross-language P2P-master trust scenarios (ADR-0040). Each lists the trust
# policy, the stored and the observed fingerprint; the expected action is
# *computed* from the shared ``evaluate_tls_trust`` so Python and Android agree on
# when an unknown master is prompted, auto-pinned or refused.
_MASTER_TRUST_SCENARIOS: tuple[tuple[str, TrustPolicy, str | None, str], ...] = (
    ("ask-unknown-prompts", TrustPolicy.ask, None, _TRUST_FP_A),
    ("ask-matched-proceeds", TrustPolicy.ask, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("ask-changed-refused", TrustPolicy.ask, _TRUST_FP_A, _TRUST_FP_B),
    ("ask-malformed-observed-refused", TrustPolicy.ask, _TRUST_FP_A, "AA:BB:CC:DD"),
    ("accept-new-unknown-pins", TrustPolicy.accept_new, None, _TRUST_FP_A),
    ("accept-new-matched-proceeds", TrustPolicy.accept_new, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("accept-new-changed-refused", TrustPolicy.accept_new, _TRUST_FP_A, _TRUST_FP_B),
    ("strict-unknown-refused", TrustPolicy.strict, None, _TRUST_FP_A),
    ("strict-matched-proceeds", TrustPolicy.strict, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("strict-changed-refused", TrustPolicy.strict, _TRUST_FP_A, _TRUST_FP_B),
)


def _pairing_scenarios() -> dict[str, Any]:
    """Serialized pairing scenarios with expectations computed from the source."""
    return {
        "pin_scenarios": [
            {
                "name": name,
                "stored": stored,
                "observed": observed,
                "expected_decision": evaluate_pin(stored, observed),
            }
            for name, stored, observed in _PIN_SCENARIOS
        ],
        "write_policy_scenarios": [
            {
                "name": name,
                "sync_direction": direction,
                "allow_unauthenticated_writes": allow_unauthenticated_writes,
                "expected_requires_key": p2p_write_requires_key(
                    direction,
                    allow_unauthenticated_writes=allow_unauthenticated_writes,
                ),
            }
            for name, direction, allow_unauthenticated_writes in _WRITE_POLICY_SCENARIOS
        ],
        "master_trust_scenarios": [
            {
                "name": name,
                "policy": policy.value,
                "stored": stored,
                "observed": observed,
                "expected_action": evaluate_tls_trust(policy, stored, observed).value,
            }
            for name, policy, stored, observed in _MASTER_TRUST_SCENARIOS
        ],
    }


# Cross-language TLS trust policy scenarios. Each lists the policy, the
# stored and the observed fingerprint; the expected action is *computed* from the
# shared ``evaluate_tls_trust`` so Python, the desktop subprocess contract and the
# Android mirror agree on when an unknown host is prompted/pinned, when a changed
# one is refused, and when ``chain`` (standard CA validation, no pinning) proceeds.
_RENDEZVOUS_TRUST_SCENARIOS: tuple[tuple[str, TrustPolicy, str | None, str | None], ...] = (
    ("ask-unknown-prompts", TrustPolicy.ask, None, _TRUST_FP_A),
    ("ask-matched-proceeds", TrustPolicy.ask, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("ask-changed-refused", TrustPolicy.ask, _TRUST_FP_A, _TRUST_FP_B),
    ("accept-new-unknown-pins", TrustPolicy.accept_new, None, _TRUST_FP_A),
    ("accept-new-matched-proceeds", TrustPolicy.accept_new, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("accept-new-changed-refused", TrustPolicy.accept_new, _TRUST_FP_A, _TRUST_FP_B),
    ("strict-unknown-refused", TrustPolicy.strict, None, _TRUST_FP_A),
    ("strict-matched-proceeds", TrustPolicy.strict, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("strict-changed-refused", TrustPolicy.strict, _TRUST_FP_A, _TRUST_FP_B),
    ("none-unknown-proceeds", TrustPolicy.none, None, _TRUST_FP_A),
    ("none-changed-proceeds", TrustPolicy.none, _TRUST_FP_A, _TRUST_FP_B),
    ("ask-missing-observed-refused", TrustPolicy.ask, _TRUST_FP_A, None),
    ("chain-unknown-proceeds", TrustPolicy.chain, None, _TRUST_FP_A),
    ("chain-changed-proceeds", TrustPolicy.chain, _TRUST_FP_A, _TRUST_FP_B),
    ("chain-missing-observed-proceeds", TrustPolicy.chain, _TRUST_FP_A, None),
    # A malformed observed value is never trusted (matches the Android mirror).
    ("accept-new-invalid-observed-refused", TrustPolicy.accept_new, None, "not-a-fingerprint"),
    ("strict-short-observed-refused", TrustPolicy.strict, None, "abcdef"),
    # ``auto`` resolves to strict (known pin) or accept-new (first use); the
    # rendezvous is self-signed, so chain validation is never available.
    ("auto-unknown-pins", TrustPolicy.auto, None, _TRUST_FP_A),
    ("auto-matched-proceeds", TrustPolicy.auto, _TRUST_FP_A, _TRUST_FP_A_COLON),
    ("auto-changed-refused", TrustPolicy.auto, _TRUST_FP_A, _TRUST_FP_B),
    ("auto-missing-observed-refused", TrustPolicy.auto, _TRUST_FP_A, None),
)


def _rendezvous_trust_scenarios() -> dict[str, Any]:
    """Serialized TLS trust scenarios with expectations from the source."""
    return {
        "trust_scenarios": [
            {
                "name": name,
                "policy": policy,
                "stored": stored,
                "observed": observed,
                "expected_action": evaluate_tls_trust(
                    resolve_auto_policy(policy, stored, chain_trusted=False), stored, observed
                ),
            }
            for name, policy, stored, observed in _RENDEZVOUS_TRUST_SCENARIOS
        ]
    }


# The advertisement of the ``rendezvous-register`` fixture (whose ``adv_mac``
# is therefore the first vector), plus a group-less peer and a non-serving one.
_ADV_MAC_VECTORS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("register-fixture", REGISTER_ADVERTISEMENT),
    (
        "no-group",
        {
            "cid": "abcdefghijklmnopqrstu",
            "bucket": "photos",
            "group": None,
            "cert_fp": "sha256:" + "0f" * 32,
            "server_ready": False,
            "prefer_master": True,
            "never_master": False,
            "inbound": False,
            "epoch": 0,
            "sync_direction": "download-only",
        },
    ),
    (
        "empty-group",
        {
            "cid": "abcdefghijklmnopqrstu",
            "bucket": "photos",
            "group": "",
            "cert_fp": "sha256:" + "0f" * 32,
            "server_ready": False,
            "prefer_master": True,
            "never_master": False,
            "inbound": False,
            "epoch": 0,
            "sync_direction": "download-only",
        },
    ),
)


def _rendezvous_adv_mac_vectors() -> dict[str, Any]:
    """``advertisement_mac`` test vectors (key, fields, expected MAC)."""
    key = FIXTURE_ADV_KEY.encode("utf-8")
    return {
        "key": FIXTURE_ADV_KEY,
        "vectors": [
            {"name": name, "fields": fields, "mac": advertisement_mac(key, **fields)}
            for name, fields in _ADV_MAC_VECTORS
        ],
    }


# Bucket-token vectors: one key, two node identities and two buckets, so a
# mirror pins both the node binding and the bucket input.
_TOKEN_NODE_FPS = (
    "sha256:" + "ab" * 32,
    "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99",
)


def _rendezvous_bucket_token_vectors() -> dict[str, Any]:
    """``derive_bucket_token`` test vectors (key, node fingerprint, bucket, token)."""
    key = FIXTURE_ADV_KEY.encode("utf-8")
    return {
        "key": FIXTURE_ADV_KEY,
        "vectors": [
            {
                "node_fp": node_fp,
                "bucket": bucket,
                "token": derive_bucket_token(key, bucket, node_fp),
            }
            for node_fp in _TOKEN_NODE_FPS
            for bucket in ("shared", "photos")
        ],
    }


def _relay_substream_vectors() -> dict[str, Any]:
    """Tunnel substream framing vectors (``relay_tunnel``), encode and decode.

    ``frames`` encode and decode both ways; ``invalid_headers`` must make the
    receiver tear the tunnel down (``decode_substream_header`` is ``None``).
    """
    frames = (
        ("data", SUBSTREAM_DATA, 0, b"client-hello"),
        ("data-high-id", SUBSTREAM_DATA, 0xFFFFFFFF, b"\x00\xff"),
        ("data-max-payload", SUBSTREAM_DATA, 7, b"\xab" * SUBSTREAM_MAX_PAYLOAD),
        ("close", SUBSTREAM_CLOSE, 3, b""),
        ("ping", SUBSTREAM_PING, 0, b""),
        ("unknown-kind", 9, 1, b"skip"),
    )
    oversize = SUBSTREAM_HEADER.pack(SUBSTREAM_DATA, 1, SUBSTREAM_MAX_PAYLOAD + 1)
    return {
        "header_size": SUBSTREAM_HEADER.size,
        "max_payload": SUBSTREAM_MAX_PAYLOAD,
        "kinds": {"data": SUBSTREAM_DATA, "close": SUBSTREAM_CLOSE, "ping": SUBSTREAM_PING},
        # ``encoded_hex`` is the whole frame; the max-payload frame, too large to
        # inline, is ``payload_len`` copies of the ``payload_fill_hex`` byte.
        "frames": [
            {
                "name": name,
                "kind": kind,
                "stream_id": stream_id,
                "payload_len": len(payload),
                "payload_sha256": sha256(payload).hexdigest(),
                "header_hex": SUBSTREAM_HEADER.pack(kind, stream_id, len(payload)).hex(),
                "encoded_hex": (
                    encode_substream(kind, stream_id, payload).hex() if len(payload) <= 64 else None
                ),
                "payload_fill_hex": payload[:1].hex() if len(payload) > 64 else None,
            }
            for name, kind, stream_id, payload in frames
        ],
        "invalid_headers": [
            {"name": "oversize-length", "header_hex": oversize.hex()},
            {"name": "short-header", "header_hex": oversize[:-1].hex()},
        ],
    }


# The bound both the node and a serving peer apply to a binding request
# (``STUN_MAX_REQUEST_BYTES`` on the client, the node's own constant).
_STUN_FIXTURE_MAX_REQUEST = 64
_STUN_FIXTURE_TXID = bytes(range(1, 13))
_STUN_OTHER_TXID = bytes(range(13, 25))


def _stun_binding_vectors() -> dict[str, Any]:
    """STUN binding codec vectors (``hsync_common.stun``), both directions.

    ``requests`` say whether a datagram is answered as a binding request under
    ``max_request_bytes``; ``responses`` are the exact success answer for a
    request from a source endpoint (``null`` when none is sent);
    ``parse`` is what a prober reads from an answer for its transaction id.
    """
    request = build_binding_request(_STUN_FIXTURE_TXID)
    with_attribute = (
        request[:2] + (8).to_bytes(2, "big") + request[4:] + bytes.fromhex("8022000474657374")
    )
    over_bound = request[:2] + (68).to_bytes(2, "big") + request[4:] + b"\x00" * 68
    requests = (
        ("bare", request),
        ("with-attribute", with_attribute),
        ("over-bound", over_bound),
        ("short", request[:19]),
        ("trailing-byte", request + b"\x00"),
        ("misaligned-length", request[:2] + (3).to_bytes(2, "big") + request[4:] + b"abc"),
        ("wrong-cookie", request[:4] + b"\x21\x12\xa4\x43" + request[8:]),
        ("binding-success-type", b"\x01\x01" + request[2:]),
        ("punch-probe", b"\x00" * 8),
    )
    sources = (
        ("ipv4", "203.0.113.7", 40000),
        ("ipv6", "2001:db8::42", 443),
        ("ipv4-mapped", "::ffff:198.51.100.9", 1),
        ("zero-port", "203.0.113.7", 0),
        ("not-an-address", "host.example", 40000),
    )
    answer_v4 = binding_response(
        request, "203.0.113.7", 40000, max_request_bytes=_STUN_FIXTURE_MAX_REQUEST
    )
    answer_v6 = binding_response(
        request, "2001:db8::42", 443, max_request_bytes=_STUN_FIXTURE_MAX_REQUEST
    )
    assert answer_v4 is not None and answer_v6 is not None
    # A software attribute before the mapped address: the parser skips it.
    padded = (
        answer_v4[:2]
        + (len(answer_v4) - 20 + 8).to_bytes(2, "big")
        + answer_v4[4:20]
        + bytes.fromhex("8022000361626300")
        + answer_v4[20:]
    )
    parses = (
        ("ipv4", answer_v4, _STUN_FIXTURE_TXID),
        ("ipv6", answer_v6, _STUN_FIXTURE_TXID),
        ("attribute-before-address", padded, _STUN_FIXTURE_TXID),
        ("other-transaction", answer_v4, _STUN_OTHER_TXID),
        ("truncated", answer_v4[:-1], _STUN_FIXTURE_TXID),
        ("request-not-response", request, _STUN_FIXTURE_TXID),
    )

    def _parsed(data: bytes, txid: bytes) -> dict[str, Any] | None:
        mapped = parse_binding_response(data, txid)
        return None if mapped is None else {"host": mapped.host, "port": mapped.port}

    return {
        "max_request_bytes": _STUN_FIXTURE_MAX_REQUEST,
        "transaction_id_hex": _STUN_FIXTURE_TXID.hex(),
        "request_hex": request.hex(),
        "requests": [
            {
                "name": name,
                "datagram_hex": data.hex(),
                "is_binding_request": is_binding_request(
                    data, max_request_bytes=_STUN_FIXTURE_MAX_REQUEST
                ),
            }
            for name, data in requests
        ],
        "responses": [
            {
                "name": name,
                "host": host,
                "port": port,
                "response_hex": (
                    answer.hex()
                    if (
                        answer := binding_response(
                            request, host, port, max_request_bytes=_STUN_FIXTURE_MAX_REQUEST
                        )
                    )
                    is not None
                    else None
                ),
            }
            for name, host, port in sources
        ],
        "parse": [
            {
                "name": name,
                "response_hex": data.hex(),
                "transaction_id_hex": txid.hex(),
                "mapped": _parsed(data, txid),
            }
            for name, data, txid in parses
        ],
    }


def _peer_auth_vectors() -> dict[str, Any]:
    """The ``p2p/3`` mutual-authentication exchange under fixed inputs.

    The four HTTPS bodies of one exchange, with and without a group, plus the
    passphrase derivation the key comes from. Two spellings of the serving
    certificate fingerprint pin its normalization.
    """
    state = ElectionState(
        server_ready=True,
        epoch=7,
        prefer_master=True,
        never_master=False,
        inbound=True,
        sync_direction="bidirectional",
    )
    server_cid, client_cid = "TestMasterX1234567890", "TestClientX1234567890"
    exchanges = []
    for group, server_fp in (("home", _TOKEN_NODE_FPS[0]), (None, _TOKEN_NODE_FPS[1])):
        transcript = PeerAuthTranscript(
            client_nonce="11" * 32,
            server_nonce="22" * 32,
            bucket="demo",
            group=group,
            server_cid=server_cid,
            client_cid=client_cid,
            server_fp=server_fp,
        )
        proof_server = server_proof(FIXTURE_ADV_KEY, transcript, state)
        proof_client = client_proof(FIXTURE_ADV_KEY, transcript)
        exchanges.append(
            {
                "bucket": transcript.bucket,
                "group": group,
                "server_fp": server_fp,
                "challenge_request": build_challenge_request(
                    cid=client_cid, client_nonce=transcript.client_nonce
                ),
                "challenge_response": build_challenge_response(
                    cid=server_cid,
                    server_nonce=transcript.server_nonce,
                    state=state,
                    proof=proof_server,
                ),
                "session_request": build_session_request(
                    cid=client_cid,
                    client_nonce=transcript.client_nonce,
                    server_nonce=transcript.server_nonce,
                    proof=proof_client,
                ),
                "session_response": build_session_response(session_token="33" * 32),
            }
        )
    return {"key": FIXTURE_ADV_KEY, "exchanges": exchanges}


# Deterministic delta-transfer example shared by the three delta fixtures.
# The base is 1 MB of pseudo-random bytes (fixed LCG seed) with 4 KB blocks —
# the same shape documented by the wire examples — and the edit replaces the
# whole second block with constant bytes, so the resulting ops are exactly:
# copy(block 0) + data(4096 B) + copy(blocks 2..255). Everything is computed
# by the real matching engine, never hand-written: the ops are byte-accurate
# (their total length always equals ``new_size``) and the SHA-256 digests are
# the real ones, so the Android parity test pins an actually-valid wire shape.
_DELTA_BLOCK = 4096
_DELTA_BASE_SIZE = 1024 * 1024  # 1 MB -> 256 blocks


def _delta_base_bytes() -> bytes:
    """Deterministic 1 MB pseudo-random base payload (fixed-seed LCG)."""
    state = 0xA5A5_5A5A
    out = bytearray(_DELTA_BASE_SIZE)
    for i in range(_DELTA_BASE_SIZE):
        state = (state * 1103515245 + 12345) & 0x7FFF_FFFF
        out[i] = (state >> 16) & 0xFF
    return bytes(out)


def _delta_example():
    """Compute the canonical base/new pair and its engine-produced delta.

    Returns ``(base, new, signatures, ops, literal_data)`` for the shared
    1 MB / 4 KB example.
    """
    base = _delta_base_bytes()
    new = bytearray(base)
    new[_DELTA_BLOCK : 2 * _DELTA_BLOCK] = b"\x5a" * _DELTA_BLOCK  # edit whole block 1
    signatures = signatures_for_data(base, _DELTA_BLOCK)
    ops, literal_data = find_matches(bytes(new), signatures, _DELTA_BLOCK)
    return base, bytes(new), signatures, ops, literal_data


def _delta_signatures() -> dict[str, Any]:
    """Block signatures for the canonical 1 MB / 4 KB delta example.

    Demonstrates the wire shape of a GET /delta/signatures response. Generated
    by the matching engine for the full 256-block base (no omitted blocks).
    """
    base, _, signatures, _, _ = _delta_example()
    return {
        "description": (
            "Block signatures for the canonical 1 MB base with 4 KB blocks "
            "(256 blocks), generated by the shared delta engine"
        ),
        "file_size": len(base),
        "block_size": _DELTA_BLOCK,
        "file_sha256": sha256(base).hexdigest(),
        "signatures": [s.to_dict() for s in signatures],
    }


def _delta_instructions() -> dict[str, Any]:
    """Delta instructions for rebuilding the edited file from base + literals.

    Demonstrates the wire shape of a delta response. Generated by the matching
    engine so ``sum(op.length) == new_size`` always holds: copy(block 0)
    + data(4096 literal bytes) + copy(blocks 2..255).
    """
    base, new, _, ops, literal_data = _delta_example()
    return dict(
        DeltaInstructions(
            new_sha256=sha256(new).hexdigest(),
            new_size=len(new),
            block_size=_DELTA_BLOCK,
            ops=tuple(ops),
            base_sha256=sha256(base).hexdigest(),
        ).to_dict(),
        literal_size=len(literal_data),
        description=(
            "Delta instructions to rebuild the edited 1 MB file from the base "
            "plus a 4096-byte literal block (edit inside block 1)"
        ),
    )


def _delta_apply_metadata() -> dict[str, Any]:
    """Metadata for POST /delta/apply, generated from the shared wire model.

    Demonstrates the multipart metadata part. Built from :class:`DeltaApplyMetadata`
    so the keys are exactly the model contract (no hand-added fields).
    """
    base, new, _, ops, literal_data = _delta_example()
    return dict(
        DeltaApplyMetadata(
            cid="TestClientX1234567890",
            base_sha256=sha256(base).hexdigest(),
            new_sha256=sha256(new).hexdigest(),
            new_size=len(new),
            block_size=_DELTA_BLOCK,
            compressed=False,
            payload_size=len(literal_data),
            ops=tuple(ops),
            mtime=1706457600.123456,
            permissions="644",
        ).to_dict(),
        description="Example metadata for POST /delta/apply (upload delta)",
    )


# Cross-language causal-resolution scenarios. Each lists the inputs to
# ``resolve_three_way`` — hashes, clocks and the ADR-0023 corrected mtimes —
# and the expected :class:`SyncDecision`, *computed* from the shared algorithm
# (never hand-written). Both the Python client tests and the Android parity
# test replay these exact inputs and must reach the same outcome, so a
# divergence fails a test instead of causing a split-brain.
_VC = "TestClientA1234567890"  # 21-char cid (is_valid_cid-compliant)
_VC_B = "TestClientB1234567890"
_CAUSAL_SCENARIOS: tuple[
    tuple[
        str,
        str | None,
        dict[str, int] | None,
        str | None,
        dict[str, int] | None,
        str | None,
        int,
        int,
    ],
    ...,
] = (
    # name, local_hash, local_vclock, remote_hash, remote_vclock, base_hash,
    # local_corrected_mtime, remote_corrected_mtime
    ("identical-content-in-sync", "h", {_VC: 1}, "h", {_VC: 1}, "h", 0, 0),
    ("both-absent-in-sync", None, None, None, None, "base", 0, 0),
    ("local-at-base-downloads", "base", {_VC: 1}, "remote", {_VC: 2}, "base", 0, 0),
    ("remote-at-base-uploads", "local", {_VC: 2}, "base", {_VC: 1}, "base", 0, 0),
    ("remote-dominates-downloads", "h1", {_VC: 1}, "h2", {_VC: 2}, "h0", 0, 0),
    ("local-dominates-uploads", "h2", {_VC: 2}, "h1", {_VC: 1}, "h0", 0, 0),
    # Hash-fallback tie-breaks (at least one corrected mtime unknown ⇒ 0).
    ("concurrent-local-wins-tie-break", "zzz", {_VC: 2}, "aaa", {_VC_B: 2}, "base", 0, 0),
    ("concurrent-remote-wins-tie-break", "aaa", {_VC: 2}, "zzz", {_VC_B: 2}, "base", 0, 0),
    ("no-base-no-clocks-local-wins", "zzz", None, "aaa", None, None, 0, 0),
    ("no-base-no-clocks-remote-wins", "aaa", None, "zzz", None, None, 0, 0),
    ("no-base-remote-has-clock-dominates", "h1", None, "h2", {_VC_B: 1}, None, 0, 0),
    ("no-base-local-has-clock-dominates", "h2", {_VC: 1}, "h1", None, None, 0, 0),
    ("equal-clocks-different-hashes-concurrent", "zzz", {_VC: 1}, "aaa", {_VC: 1}, "base", 0, 0),
    ("relay-dominates-no-false-conflict", "h0", {_VC: 3}, "h1", {_VC: 3, _VC_B: 1}, "h0", 0, 0),
    # Corrected-mtime tie-breaks (ADR-0023): the newer corrected mtime wins and
    # beats any hash order — the hash fallback is bypassed when both are known.
    ("corrected-mtime-local-newer-wins", "aaa", {_VC: 2}, "zzz", {_VC_B: 2}, "base", 200, 100),
    ("corrected-mtime-remote-newer-wins", "zzz", {_VC: 2}, "aaa", {_VC_B: 2}, "base", 100, 200),
    (
        "corrected-mtime-equal-falls-back-to-hash",
        "zzz",
        {_VC: 2},
        "aaa",
        {_VC_B: 2},
        "base",
        150,
        150,
    ),
    (
        "corrected-mtime-local-only-falls-back-to-hash",
        "zzz",
        {_VC: 2},
        "aaa",
        {_VC_B: 2},
        "base",
        100,
        0,
    ),
    (
        "corrected-mtime-remote-only-falls-back-to-hash",
        "aaa",
        {_VC: 2},
        "zzz",
        {_VC_B: 2},
        "base",
        0,
        100,
    ),
)


def _causal_resolution_scenarios() -> dict[str, Any]:
    """Serialized causal-resolution scenarios with expectations computed from the source."""
    return {
        "scenarios": [
            {
                "name": name,
                "local_hash": local_hash,
                "local_vclock": local_vclock,
                "remote_hash": remote_hash,
                "remote_vclock": remote_vclock,
                "base_hash": base_hash,
                "local_corrected_mtime": local_corrected,
                "remote_corrected_mtime": remote_corrected,
                "expected_decision": resolve_three_way(
                    local_hash,
                    local_vclock,
                    remote_hash,
                    remote_vclock,
                    base_hash,
                    local_corrected_mtime=local_corrected,
                    remote_corrected_mtime=remote_corrected,
                ).value,
            }
            for (
                name,
                local_hash,
                local_vclock,
                remote_hash,
                remote_vclock,
                base_hash,
                local_corrected,
                remote_corrected,
            ) in _CAUSAL_SCENARIOS
        ]
    }


# Cross-language causal tombstone-merge scenarios. Each lists a stored marker
# (or ``None``) and an incoming remote marker, with the expected decision
# (``adopt`` | ``keep``) *computed from the shared algorithm* via
# ``tombstone_merge_decision`` — never hand-written. The Android parity test
# replays these exact inputs and must reach the same outcome (ADR-0003).
_TVC = "TestClientA1234567890"
_TVC_B = "TestClientB1234567890"
_TOMB_TS = 1_700_000_000  # stable informational timestamp (never decides)


def _tomb_entry(
    sha: str,
    vclock: dict[str, int],
    version_id: str = "v1",
    origin_cid: str | None = _TVC,
) -> TombstoneEntry:
    return TombstoneEntry(
        sha256=sha, version_id=version_id, origin_cid=origin_cid, ts=_TOMB_TS, vclock=vclock
    )


_TOMBSTONE_SCENARIOS: tuple[tuple[str, TombstoneEntry | None, TombstoneEntry], ...] = (
    ("no-existing-adopts", None, _tomb_entry("aaa", {_TVC: 1})),
    (
        "existing-dominates-keeps",
        _tomb_entry("aaa", {_TVC: 2, _TVC_B: 1}),
        _tomb_entry("bbb", {_TVC: 1}),
    ),
    (
        "incoming-dominates-adopts",
        _tomb_entry("aaa", {_TVC: 1}),
        _tomb_entry("bbb", {_TVC: 2, _TVC_B: 1}),
    ),
    (
        "concurrent-incoming-wins-sha",
        _tomb_entry("aaa", {_TVC: 2}),
        _tomb_entry("zzz", {_TVC_B: 2}),
    ),
    (
        "concurrent-existing-wins-sha",
        _tomb_entry("zzz", {_TVC: 2}),
        _tomb_entry("aaa", {_TVC_B: 2}),
    ),
    (
        "equal-clock-anomaly-incoming-wins-sha",
        _tomb_entry("aaa", {_TVC: 1}),
        _tomb_entry("zzz", {_TVC: 1}, version_id="v1", origin_cid=_TVC_B),
    ),
    (
        "equal-clock-anomaly-existing-wins-sha",
        _tomb_entry("zzz", {_TVC: 1}),
        _tomb_entry("aaa", {_TVC: 1}, version_id="v1", origin_cid=_TVC_B),
    ),
)


def _causal_tombstone_scenarios() -> dict[str, Any]:
    """Serialized causal tombstone-merge scenarios with computed expectations."""
    return {
        "scenarios": [
            {
                "name": name,
                "existing": None if existing is None else dict(existing),
                "incoming": dict(incoming),
                "expected_decision": tombstone_merge_decision(existing, incoming),
            }
            for name, existing, incoming in _TOMBSTONE_SCENARIOS
        ]
    }


# Cross-language ``HSYNC_NTP_HOSTS`` parse scenarios. ``expected`` is computed
# from the shared ``parse_ntp_targets`` (never hand-written); the fallback case
# (every entry malformed) uses the ``"DEFAULTS"`` marker so the Kotlin parity
# test asserts the fallback against its own default-host list instead of a
# hard-coded copy.
_NTP_SCENARIOS: tuple[tuple[str, str, bool], ...] = (
    ("plain", "a.example", False),
    ("host-port", "b.example:9000", False),
    ("ipv6-bracketed", "[2001:db8::1]:123", False),
    ("ipv6-port", "[::1]:8123", False),
    ("bare-ipv6", "::1", False),
    ("malformed-port-mixed", "ok.example,bad:notaport", False),
    ("all-bad-defaults", "bad:notaport", True),
)


def _ntp_targets_scenarios() -> dict[str, Any]:
    """Serialized NTP-target scenarios with expectations computed from the source."""
    scenarios: list[dict[str, Any]] = []
    for name, raw, defaults_marker in _NTP_SCENARIOS:
        if defaults_marker:
            expected: Any = "DEFAULTS"
        else:
            expected = [[host, port] for host, port in parse_ntp_targets(raw)]
        scenarios.append({"name": name, "input": raw, "expected": expected})
    return {"scenarios": scenarios}


# Cross-language conflicted-copy naming scenarios (ADR-0021). ``expected`` is
# computed from ``conflicted_copy_name``; every path carries a directory because
# the Python callers pass absolute paths (a bare name would gain a ``./`` prefix),
# and names ending in a period are omitted because path validation rejects them.
_CONFLICT_COPY_TS = "20250120T080000Z"
_CONFLICT_COPY_SCENARIOS: tuple[tuple[str, str, str | None], ...] = (
    ("with-extension", "docs/report.txt", "TestClientA1234567890"),
    ("without-extension", "docs/README", "TestClientA1234567890"),
    ("dotfile", "home/.bashrc", "TestClientA1234567890"),
    ("dotfile-with-extension", "home/.config.json", "TestClientA1234567890"),
    ("multiple-extensions", "a/archive.tar.gz", "TestClientA1234567890"),
    ("unicode-name", "d/caf\u00e9.txt", "TestClientA1234567890"),
    ("unsafe-cid", "d/f.txt", "bad/cid!@#"),
    ("missing-cid", "d/f.txt", None),
    ("full-length-name", "d/" + "x" * 251 + ".txt", "TestClientA1234567890"),
    ("multibyte-full-length-name", "d/" + "\u00e9" * 124 + ".txt", "TestClientA1234567890"),
    ("overlong-suffix", "d/a." + "y" * 250, "TestClientA1234567890"),
)


def _conflict_copy_name_scenarios() -> dict[str, Any]:
    """Serialized conflicted-copy naming scenarios with computed expectations."""
    return {
        "ts": _CONFLICT_COPY_TS,
        "scenarios": [
            {
                "name": name,
                "path": path,
                "cid": cid,
                "expected": conflicted_copy_name(path, cid, _CONFLICT_COPY_TS),
            }
            for name, path, cid in _CONFLICT_COPY_SCENARIOS
        ],
    }


# Name cases both languages must judge alike: the wire check and the reduction of
# a system-provided name.
_DEVICE_NAME_SCENARIOS: tuple[tuple[str, str], ...] = (
    ("plain", "nas-studio"),
    ("spaces", "Studio PC"),
    ("apostrophe-and-accents", "Mario\u2019s caff\u00e8"),
    ("non-latin", "\u30ce\u30fc\u30c8PC"),
    ("emoji", "\U0001f4bb laptop"),
    ("markup", "<b>&amp;{x}"),
    ("max-length", "n" * DEVICE_NAME_MAX_LENGTH),
    ("max-length-astral", "\U0001f4bb" * DEVICE_NAME_MAX_LENGTH),
    ("too-long", "n" * (DEVICE_NAME_MAX_LENGTH + 1)),
    ("too-long-astral", "\U0001f4bb" * (DEVICE_NAME_MAX_LENGTH + 1)),
    ("empty", ""),
    ("blank", "   "),
    ("surrounding-space", " nas "),
    ("inner-space-run", "nas   studio"),
    ("newline", "nas\nforged log line"),
    ("nul", "nas\x00"),
    ("escape-sequence", "nas\x1b[31m"),
    ("bidi-override", "nas\u202egnp"),
    ("zero-width", "na\u200bs"),
    ("soft-hyphen", "na\u00ads"),
    ("byte-order-mark", "\ufeffnas"),
    ("tag-character", "nas\U000e0041"),
    ("only-forbidden", "\u200b\u202e"),
)


def _device_name_scenarios() -> dict[str, Any]:
    """Device-name cases with the expected wire verdict and sanitized form."""
    return {
        "max_length": DEVICE_NAME_MAX_LENGTH,
        "scenarios": [
            {
                "name": name,
                "value": value,
                "valid": is_valid_device_name(value),
                "sanitized": sanitize_device_name(value),
            }
            for name, value in _DEVICE_NAME_SCENARIOS
        ],
    }


def _p2p_group_presence_payload() -> dict[str, Any]:
    """A deterministic roster covering every connection/inventory/activity axis."""
    return GroupPresence(
        authority_cid="AlphaMaster1234567890",
        authority_instance="fixture-stint",
        generation=3,
        revision=7,
        updated_at=1_700_000_000.0,
        devices=(
            DevicePresence(
                cid="AlphaMaster1234567890",
                label="alpha",
                role="master",
                connection=ConnectionState.CONNECTED,
                activity=ActivityState.IDLE,
                inventory=InventoryState.NOT_APPLICABLE,
            ),
            DevicePresence(
                cid="BravoMember1234567890",
                label="bravo",
                role="member",
                connection=ConnectionState.CONNECTED,
                activity=ActivityState.IDLE,
                inventory=InventoryState.PUBLISHED,
                last_seen=1_700_000_001.0,
                backlog=Backlog(pending_here=2, pending_there=1, held=12),
            ),
            DevicePresence(
                cid="CharlieMember12345678",
                label="charlie",
                role="member",
                connection=ConnectionState.CONNECTED,
                activity=ActivityState.TRANSFERRING,
                inventory=InventoryState.PENDING,
                last_seen=1_700_000_002.0,
            ),
            DevicePresence(
                cid="DeltaMember1234567890",
                label="delta",
                role="member",
                connection=ConnectionState.OFFLINE,
                activity=ActivityState.UNKNOWN,
                inventory=InventoryState.UNKNOWN,
                last_seen=1_699_999_900.0,
            ),
        ),
    ).to_payload()


def _stream_session_scenarios() -> dict[str, Any]:
    """One valid body per early-transfer message (ADR-0070)."""
    return {
        "open_request": StreamOpenRequest(path="videos/recording.ts").model_dump(),
        "open_response": StreamOpenResponse(
            stream_id="0123456789abcdef0123456789abcdef",
            block_size=STREAM_BLOCK_SIZE,
            lease_s=STREAM_LEASE_S,
        ).model_dump(),
        "progress_response": StreamProgressResponse(received=2 * STREAM_BLOCK_SIZE).model_dump(),
        "commit_request": StreamCommitRequest(
            path="videos/recording.ts",
            size=2 * STREAM_BLOCK_SIZE + 1,
            sha256sum="ab" * 32,
            mtime=1_760_000_000,
            permissions="644",
            vclock='{"TestClientX1234567890":1}',
            version_id="v1",
            corrected_mtime=1_760_000_000,
        ).model_dump(),
        "max_write_bytes": STREAM_MAX_WRITE_BYTES,
    }


def _stream_read_scenarios() -> dict[str, Any]:
    """One valid instance of every early-download message (ADR-0071)."""
    read_id = "fedcba9876543210fedcba9876543210"
    path = "videos/recording.ts"
    size = STREAM_BLOCK_SIZE + 1
    return {
        "open_growing": StreamOpenFrame(
            read_id=read_id, path=path, block_size=STREAM_BLOCK_SIZE, available=0
        ).to_wire(),
        "open_complete": StreamOpenFrame(
            read_id=read_id,
            path=path,
            block_size=STREAM_BLOCK_SIZE,
            available=0,
            size=size,
            sha256sum=_FIXTURE_SHA256,
        ).to_wire(),
        "progress": StreamProgressFrame(read_id=read_id, available=STREAM_BLOCK_SIZE).to_wire(),
        "closed_committed": StreamClosedFrame(
            read_id=read_id,
            outcome="committed",
            path=path,
            size=size,
            sha256sum=_FIXTURE_SHA256,
        ).to_wire(),
        "closed_discarded": StreamClosedFrame(read_id=read_id, outcome="discarded").to_wire(),
        "manifest": StreamManifest(
            path=path,
            size=size,
            sha256sum=_FIXTURE_SHA256,
            block_size=STREAM_BLOCK_SIZE,
            blocks=["ab" * 32, "cd" * 32],
        ).to_wire(),
    }


def build_fixtures() -> dict[str, dict[str, Any]]:
    """Build every golden fixture, keyed by its snapshot file stem.

    The keys map 1:1 to the committed ``protocol/fixtures/<key>.json`` files and
    to the resources copied into the Android contract test.
    """
    return {
        "device-name-scenarios": _device_name_scenarios(),
        "stream-session-scenarios": _stream_session_scenarios(),
        "stream-read-scenarios": _stream_read_scenarios(),
        "ws-auth-request": dict(
            build_ws_auth_request(
                token=FIXTURE_TOKEN,
                label=_FIXTURE_LABEL,
                app_version=FIXTURE_APP_VERSION,
                capabilities=_FIXTURE_CAPS,
            )
        ),
        "ws-auth-ok": dict(
            build_ws_auth_ok(app_version=FIXTURE_APP_VERSION, capabilities=_FIXTURE_CAPS)
        ),
        "ws-auth-error": dict(
            build_ws_auth_error(error="protocol_incompatible", client_protocol_version="ws/0")
        ),
        "ws-ping": {"type": "ping"},
        "ws-pong": {"type": "pong"},
        "ws-presence": dict(build_ws_presence(connected=3, total=5)),
        "ws-file-event": _file_event(),
        "p2p-txt-record": _p2p_txt_record(),
        "p2p-txt-seeder-record": _p2p_txt_seeder_record(),
        "p2p-sources-request": _p2p_sources_request(),
        "p2p-sources-response": _p2p_sources_response(),
        "p2p-wss-auth-required": dict(build_p2p_auth_required(capabilities=_FIXTURE_P2P_CAPS)),
        "p2p-wss-auth": dict(
            build_p2p_auth(
                cid="TestClientX1234567890",
                label=_FIXTURE_LABEL,
                capabilities=_FIXTURE_P2P_CAPS,
            )
        ),
        "p2p-wss-auth-ok": dict(build_p2p_auth_ok(capabilities=_FIXTURE_P2P_CAPS)),
        "p2p-wss-auth-failed": dict(build_p2p_auth_failed(reason="invalid_frame")),
        "p2p-wss-hello-master": dict(build_p2p_hello(capabilities=_FIXTURE_P2P_CAPS)),
        "p2p-wss-hello-slave": dict(
            build_p2p_hello(
                capabilities=_FIXTURE_P2P_CAPS,
                cid="TestClientX1234567890",
                label=_FIXTURE_LABEL,
            )
        ),
        "p2p-wss-inventory-snapshot": _p2p_inventory_snapshot(),
        "p2p-wss-inventory-empty-snapshot": _p2p_inventory_empty_snapshot(),
        "p2p-wss-inventory-delta-upsert": _p2p_inventory_delta_upsert(),
        "p2p-wss-inventory-delta-delete": _p2p_inventory_delta_delete(),
        "p2p-wss-inventory-ack-ok": dict(build_p2p_inventory_ack(gen=1, seq=0, status="ok")),
        "p2p-wss-inventory-ack-resync": dict(
            build_p2p_inventory_ack(gen=1, seq=3, status="resync")
        ),
        "p2p-wss-inventory-ack-rejected": dict(
            build_p2p_inventory_ack(gen=1, seq=1, status="rejected", reason="quota")
        ),
        "p2p-wss-file-progress": _p2p_file_progress(),
        "p2p-wss-presence": dict(build_p2p_group_presence(_p2p_group_presence_payload())),
        "p2p-presence-bootstrap": dict(
            build_p2p_presence_bootstrap(
                session_token=FIXTURE_TOKEN,
                presence=_p2p_group_presence_payload(),
            )
        ),
        "p2p-election-scenarios": _election_scenarios(),
        "p2p-pairing-scenarios": _pairing_scenarios(),
        "p2p-rendezvous-trust-scenarios": _rendezvous_trust_scenarios(),
        "p2p-rendezvous-adv-mac": _rendezvous_adv_mac_vectors(),
        "p2p-rendezvous-bucket-token": _rendezvous_bucket_token_vectors(),
        "p2p-peer-auth": _peer_auth_vectors(),
        "p2p-relay-substream": _relay_substream_vectors(),
        "p2p-stun-binding": _stun_binding_vectors(),
        "causal-resolution-scenarios": _causal_resolution_scenarios(),
        "causal-tombstone-scenarios": _causal_tombstone_scenarios(),
        "ntp-targets-scenarios": _ntp_targets_scenarios(),
        "conflict-copy-name-scenarios": _conflict_copy_name_scenarios(),
        "ws-dir-delete-event": _dir_delete_event(),
        "delta-signatures": _delta_signatures(),
        "delta-instructions": _delta_instructions(),
        "delta-apply-metadata": _delta_apply_metadata(),
        # Not a wire message: the sync-trash record/policy contract of ADR-0056,
        # published so the Android store cannot silently fork it.
        "trash-contract": build_trash_contract(),
        **build_rdv_fixtures(),
    }
