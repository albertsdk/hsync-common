# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""``rdv/1`` rendezvous wire contract: the single source of truth.

Every ``rdv/1`` frame is a strict pydantic model defined here, and both ends of
the wire use them: the ``hsync-client`` builds and checks its requests and
validates the node's replies with them, and the ``hsync-rendezvous`` daemon
parses requests and serializes replies with them. The language-neutral
artifacts are generated from these models and committed: the JSON Schema
(``RDV_SCHEMA_PATH``, see :func:`build_rdv_schema`) and the golden fixtures,
valid frames plus the ``rendezvous-invalid-frames`` conformance vectors
(``hsync_common.protocol.fixtures``). ``hsync-rendezvous/protocol-spec/rdv-1.md``
specifies the semantics; every other implementation (the Kotlin mirror, the C
node) conforms to the schema and the vectors.

Parsing is strict (``ConfigDict(strict=True, extra="forbid")``): JSON types are
never coerced (``1`` is not ``true``, ``"5"`` is not ``5``), an undeclared field
rejects the frame, and ``null`` is accepted only by a field declared nullable,
where it means the value is absent. Clients omit an absent optional value; the
node emits it as ``null``. A frame either validates whole or is rejected whole.

``register`` and ``peers[]`` carry the **election advertisement**
(``server_ready``/``prefer_master``/``never_master``/``inbound``/``epoch``/
``sync_direction``): the values the mDNS TXT record carries, relayed verbatim by
the node so a rendezvous-discovered peer feeds the shared election in
:mod:`hsync_common.protocol.p2p` exactly like a LAN-discovered one. The node
never interprets them; ``adv_mac`` (group-key MAC, :mod:`.rdv_tokens`) lets a
key holder authenticate them.

The **data relay** frames (``relay_listen``/``relay_ping``/``relay_connect``/
``relay_attach`` and the ``relay_*`` replies) carry the peers' TLS bytes
through the node; the relayed stream is opaque to it.

Consumers: ``hsync-client`` (rendezvous client and data relay), ``hsync-rendezvous``
(the node), the schema/fixture exporter and the drift tests.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from hsync_common.endpoint import is_valid_endpoint_host
from hsync_common.ids import CID_PATTERN
from hsync_common.path_validation import BUCKET_NAME_PATTERN, MAX_BUCKET_NAME_LENGTH
from hsync_common.protocol.p2p import EPOCH_MAX
from hsync_common.protocol.pairing import parse_fingerprint
from hsync_common.protocol.rdv_tokens import ADV_MAC_LEN, BUCKET_TOKEN_LEN

__all__ = [
    "CAPACITY_MAX",
    "CONNECTED_MAX",
    "PROTOCOL_VERSION_RDV",
    "QUERY_LIMIT_DEFAULT",
    "QUERY_LIMIT_MAX",
    "RDV_ALPN",
    "RDV_FRAME_ADAPTER",
    "RDV_IDLE_TIMEOUT",
    "RDV_REPLY_ADAPTER",
    "RELAY_ID_LEN",
    "BucketProto",
    "Endpoint",
    "ObservedEndpoint",
    "RdvAck",
    "RdvError",
    "RdvFrame",
    "RdvLeave",
    "RdvPeer",
    "RdvQuery",
    "RdvQueryError",
    "RdvRefresh",
    "RdvRegister",
    "RdvRelayAttach",
    "RdvRelayConnect",
    "RdvRelayError",
    "RdvRelayIncoming",
    "RdvRelayListen",
    "RdvRelayListening",
    "RdvRelayOk",
    "RdvRelayPing",
    "RdvReply",
    "RdvResponse",
    "SyncDirection",
    "build_rdv_schema",
]

# Per-channel protocol version. Bump the suffix on any breaking change to the
# wire shape; peers then hard-fail instead of drifting.
PROTOCOL_VERSION_RDV: Literal["rdv/1"] = "rdv/1"

# QUIC ALPN offered by the node's TLS handshake.
RDV_ALPN = "hsync-rdv/1"

# A connection with no frame activity for this long is dropped, by both sides.
RDV_IDLE_TIMEOUT = 30.0

# Data-relay session id: hex(16 random bytes), chosen by the node per pairing.
RELAY_ID_LEN = 32

# Advisory service-capacity hint (``0`` = not a seeder). Mirrors the range of
# the authenticated ``serve_slots`` (ADR-0030), which stays authoritative.
CAPACITY_MAX = 32

# Advisory ``connected`` count: inside the exactly representable integer range
# of a JSON number.
CONNECTED_MAX = 2**53

# ``query.limit`` bounds; the default is what a query that omits it asks for.
# Consumers: hsync-client (the query builder default).
QUERY_LIMIT_DEFAULT = 20
QUERY_LIMIT_MAX = 50

_GROUP_MAX_LEN = 128
_CERT_FP_MAX_LEN = 256
_VERSION_MAX_LEN = 64
_ENDPOINT_HOST_MAX_LEN = 255
_ENDPOINTS_MAX = 16
_TTL_MAX = 3600

BucketProto = Literal["tcp", "udp"]

# The canonical vocabulary of ``hsync_common.protocol.pairing.SYNC_DIRECTIONS``
# (pinned together by the drift tests).
SyncDirection = Literal["bidirectional", "upload-only", "download-only"]

# Uniform refusal codes of ``response``: ``token_required`` (authorization,
# never a bucket-existence oracle), ``rate_limited`` (``retry_after`` = limiter
# refill) and ``overloaded`` (the node is at its capacity ceiling; advisory
# backpressure).
RdvQueryError = Literal["token_required", "rate_limited", "overloaded"]
# ``relay_error`` adds ``relay_unavailable`` (relay disabled, no listener for the
# target, or the listener did not attach). Kept a flat ``Literal`` so consumers
# can enumerate it with ``get_args``.
RdvError = Literal["token_required", "rate_limited", "overloaded", "relay_unavailable"]


def _checked(check: Callable[[str], bool], error: str) -> AfterValidator:
    """Validator for a string domain whose grammar is not a regular expression."""

    def validate(value: str) -> str:
        if not check(value):
            raise ValueError(error)
        return value

    return AfterValidator(validate)


def _lower_hex(length: int) -> str:
    return rf"^[0-9a-f]{{{length}}}$"


Cid = Annotated[str, Field(pattern=CID_PATTERN)]
BucketName = Annotated[
    str, Field(min_length=1, max_length=MAX_BUCKET_NAME_LENGTH, pattern=BUCKET_NAME_PATTERN)
]
Group = Annotated[str, Field(min_length=1, max_length=_GROUP_MAX_LEN)]
# HMAC-SHA256 bucket token (``rdv_tokens.derive_bucket_token``).
BucketToken = Annotated[str, Field(pattern=_lower_hex(BUCKET_TOKEN_LEN))]
# Group-key MAC over the identity and election advertisement; the node cannot
# verify it and relays it verbatim, so only its shape is enforced.
AdvMac = Annotated[str, Field(pattern=_lower_hex(ADV_MAC_LEN))]
RelayId = Annotated[str, Field(pattern=_lower_hex(RELAY_ID_LEN))]
# A host third parties dial: an IP literal or an LDH name, never a loopback,
# link-local, multicast, unspecified or reserved literal.
EndpointHost = Annotated[
    str,
    Field(min_length=1, max_length=_ENDPOINT_HOST_MAX_LEN),
    _checked(is_valid_endpoint_host, "endpoint host must be a dialable IP literal or DNS name"),
]
# A full SHA-256 digest in the ``parse_fingerprint`` grammar (``sha256:<hex>``,
# bare hex or separator-grouped hex): anything shorter is unusable for pinning.
CertificateFingerprint = Annotated[
    str,
    Field(min_length=1, max_length=_CERT_FP_MAX_LEN),
    _checked(
        lambda value: parse_fingerprint(value) is not None,
        "cert_fp must be a SHA-256 certificate fingerprint",
    ),
]
Port = Annotated[int, Field(ge=1, le=65535)]
Ttl = Annotated[int, Field(ge=1, le=_TTL_MAX)]
Capacity = Annotated[int, Field(ge=0, le=CAPACITY_MAX)]
Connected = Annotated[int, Field(ge=0, le=CONNECTED_MAX)]
Epoch = Annotated[int, Field(ge=0, le=EPOCH_MAX)]
RetryAfter = Annotated[int, Field(ge=1)]


class _WireModel(BaseModel):
    """Strict, immutable wire shape: no coercion, no undeclared field."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Endpoint(_WireModel):
    """An advertised listen endpoint (``register.endpoints[]``, ``peers[].endpoints``)."""

    proto: BucketProto
    host: EndpointHost
    port: Port


class ObservedEndpoint(_WireModel):
    """The source endpoint the node observed (STUN echo in ``ack``)."""

    proto: BucketProto
    ip: str
    port: Port


class _Frame(_WireModel):
    """Envelope of every frame: the version and the ``type`` discriminator."""

    protocol_version: Literal["rdv/1"]


class _BucketFrame(_Frame):
    """A frame scoped to one bucket, with the optional authorizing token."""

    cid: Cid
    bucket: BucketName
    bucket_token: BucketToken | None = None


class _GroupBucketFrame(_BucketFrame):
    """A bucket frame scoped to an optional group."""

    group: Group | None = None


class RdvRegister(_GroupBucketFrame):
    """Announce presence in a bucket (first contact, and any advertisement change).

    ``capacity`` is the advisory service-capacity hint; the election
    advertisement and ``adv_mac`` are relayed verbatim on every ``query`` peer.
    ``refresh`` never changes them: a new value requires a new ``register``.
    """

    type: Literal["register"]
    cert_fp: CertificateFingerprint
    version: str = Field(min_length=1, max_length=_VERSION_MAX_LEN)
    capacity: Capacity = 0
    endpoints: list[Endpoint] = Field(default_factory=list, max_length=_ENDPOINTS_MAX)
    connected: Connected | None = None
    server_ready: bool = False
    prefer_master: bool = False
    never_master: bool = False
    inbound: bool = False
    epoch: Epoch = 0
    sync_direction: SyncDirection = "bidirectional"
    adv_mac: AdvMac | None = None


class RdvRefresh(_GroupBucketFrame):
    """Renew the record's TTL; ``connected`` is the only value it may update."""

    type: Literal["refresh"]
    connected: Connected | None = None


class RdvLeave(_BucketFrame):
    """Announce departure (honoured only from the record's owner)."""

    type: Literal["leave"]


class RdvQuery(_Frame):
    """Ask for a random sample of the bucket's peers (never a targeted lookup)."""

    type: Literal["query"]
    bucket: BucketName
    group: Group | None = None
    bucket_token: BucketToken | None = None
    limit: int = Field(default=QUERY_LIMIT_DEFAULT, ge=1, le=QUERY_LIMIT_MAX)


class RdvRelayListen(_GroupBucketFrame):
    """Register a data-relay listener; its stream becomes the control stream."""

    type: Literal["relay_listen"]


class RdvRelayPing(_Frame):
    """Keepalive on a listener control stream (no reply)."""

    type: Literal["relay_ping"]
    cid: Cid
    bucket: BucketName


class RdvRelayConnect(_GroupBucketFrame):
    """Ask to be paired with ``target_cid``'s listener on a fresh stream."""

    type: Literal["relay_connect"]
    target_cid: Cid


class RdvRelayAttach(_BucketFrame):
    """Attach a fresh stream to one relayed session; the rest of it is opaque."""

    type: Literal["relay_attach"]
    relay_id: RelayId


class RdvAck(_Frame):
    """Reply to ``register``/``refresh``: the observed endpoint and the record TTL."""

    type: Literal["ack"]
    observed_endpoint: ObservedEndpoint
    ttl: Ttl
    server_time: str
    retry_after: RetryAfter | None = None


class RdvPeer(_WireModel):
    """One peer of a ``response`` sample, relayed from its ``register``.

    ``reachable`` is false when the peer advertised no endpoint: there is then no
    address a third party can dial. ``capacity`` and the election advertisement
    are advisory and unauthenticated; ``adv_mac`` (when the peer sent one) lets
    a key holder authenticate the advertisement.
    """

    cid: Cid
    endpoints: list[Endpoint] = Field(max_length=_ENDPOINTS_MAX)
    cert_fp: CertificateFingerprint
    bucket: BucketName
    group: Group | None = None
    version: str = Field(min_length=1, max_length=_VERSION_MAX_LEN)
    capacity: Capacity
    connected: Connected
    reachable: bool
    server_ready: bool
    prefer_master: bool
    never_master: bool
    inbound: bool
    epoch: Epoch
    sync_direction: SyncDirection
    adv_mac: AdvMac | None = None


class RdvResponse(_Frame):
    """Reply to ``query``: a random peer sample, or a uniform refusal (``error``)."""

    type: Literal["response"]
    peers: list[RdvPeer]
    count: int = Field(ge=0)
    ttl: Ttl
    error: RdvQueryError | None = None
    retry_after: RetryAfter | None = None

    @model_validator(mode="after")
    def _count_matches_peers(self) -> Self:
        if self.count != len(self.peers):
            raise ValueError("count must equal the number of peers")
        return self


class RdvRelayListening(_Frame):
    """Node to listener: the relay listener is registered."""

    type: Literal["relay_listening"]
    ttl: Ttl


class RdvRelayIncoming(_Frame):
    """Node to listener: requester ``cid`` wants one session, attachable for ``expires_in`` s."""

    type: Literal["relay_incoming"]
    relay_id: RelayId
    cid: Cid
    expires_in: Ttl


class RdvRelayOk(_Frame):
    """Node to requester: the pairing exists and the stream is now opaque."""

    type: Literal["relay_ok"]
    relay_id: RelayId


class RdvRelayError(_Frame):
    """Node to client: a relay request was refused."""

    type: Literal["relay_error"]
    error: RdvError
    retry_after: RetryAfter | None = None


# Client-to-node frames, dispatched on ``type``.
RdvFrame = Annotated[
    RdvRegister
    | RdvRefresh
    | RdvLeave
    | RdvQuery
    | RdvRelayListen
    | RdvRelayPing
    | RdvRelayConnect
    | RdvRelayAttach,
    Field(discriminator="type"),
]
RDV_FRAME_ADAPTER: TypeAdapter[RdvFrame] = TypeAdapter(RdvFrame)

# Node-to-client frames, dispatched on ``type``.
RdvReply = Annotated[
    RdvAck | RdvResponse | RdvRelayListening | RdvRelayIncoming | RdvRelayOk | RdvRelayError,
    Field(discriminator="type"),
]
RDV_REPLY_ADAPTER: TypeAdapter[RdvReply] = TypeAdapter(RdvReply)


def build_rdv_schema() -> dict[str, Any]:
    """The committed JSON Schema of every ``rdv/1`` frame (``RDV_SCHEMA_PATH``).

    Grammars that are not regular expressions (``endpoints[].host``,
    ``cert_fp``) carry their rule in the field description; the conformance
    vectors pin them for every implementation.
    """
    frame = RDV_FRAME_ADAPTER.json_schema(ref_template="#/$defs/{model}")
    reply = RDV_REPLY_ADAPTER.json_schema(ref_template="#/$defs/{model}")
    definitions = {**frame.pop("$defs"), **reply.pop("$defs")}
    for model, field, rule in (
        ("Endpoint", "host", "IP literal or LDH DNS name a remote peer can dial"),
        ("RdvRegister", "cert_fp", "SHA-256 digest: sha256:<hex>, bare hex or grouped hex"),
        ("RdvPeer", "cert_fp", "SHA-256 digest: sha256:<hex>, bare hex or grouped hex"),
    ):
        definitions[model]["properties"][field]["description"] = rule
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"HSYNC {PROTOCOL_VERSION_RDV} rendezvous frames",
        "$defs": {**definitions, "RdvFrame": frame, "RdvReply": reply},
        "oneOf": [{"$ref": "#/$defs/RdvFrame"}, {"$ref": "#/$defs/RdvReply"}],
    }
