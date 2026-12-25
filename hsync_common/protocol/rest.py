# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Canonical REST surface of the hsync server (single source of truth).

The FastAPI app in ``hsync-server`` registers exactly these paths and the
committed OpenAPI snapshot (:data:`hsync_common.protocol.REST_OPENAPI_PATH`) is
generated from it. Naming the surface here lets the Python consumers
(``hsync-client``, and ``hsync-server`` where useful) and the ``hsync-android``
mirror build requests from one definition instead of hand-written literals.

:data:`REST_PATH_TEMPLATES` is compared byte-for-byte with the snapshot by
``tests/test_protocol_rest.py``, so a server route change cannot silently
diverge the clients.

Consumers: ``hsync-client`` (server API requests; the peer-download plane it
mirrors) and the ``hsync-android`` mirror.
"""

from __future__ import annotations

__all__ = [
    "ADMIN_SESSION_COOKIE",
    "HEADER_ADMIN_BACKGROUND",
    "HEADER_ADMIN_CSRF",
    "PROMETHEUS_CONTENT_TYPE",
    "REST_ADMIN_ACTIVITY_PATH",
    "REST_ADMIN_AUDIT_PATH",
    "REST_ADMIN_BUCKETS_PATH",
    "REST_ADMIN_BUCKET_HISTORY_PATH",
    "REST_ADMIN_BUCKET_HISTORY_RESTORE_PATH",
    "REST_ADMIN_CLIENTS_PATH",
    "REST_ADMIN_CLIENT_DISABLE_PATH",
    "REST_ADMIN_CLIENT_ENABLE_PATH",
    "REST_ADMIN_CLIENT_EXPIRY_PATH",
    "REST_ADMIN_CLIENT_PATH",
    "REST_ADMIN_CLIENT_ROLE_PATH",
    "REST_ADMIN_CLIENT_ROTATE_KEY_PATH",
    "REST_ADMIN_CONFIG_PATH",
    "REST_ADMIN_CONNECTIONS_PATH",
    "REST_ADMIN_CONNECTION_PATH",
    "REST_ADMIN_HISTORY_PRUNE_PATH",
    "REST_ADMIN_OVERVIEW_PATH",
    "REST_ADMIN_PRUNE_BACKUPS_PATH",
    "REST_ADMIN_PRUNE_CONFLICTS_PATH",
    "REST_ADMIN_SESSION_PATH",
    "REST_ADMIN_UPDATE_CHECK_PATH",
    "REST_ADMIN_UPDATE_PATH",
    "REST_API_PREFIX",
    "REST_BUCKETS_PREFIX",
    "REST_BUCKET_EVENTS_PATH_TEMPLATE",
    "REST_BUCKET_PATH_TEMPLATE",
    "REST_DELTA_APPLY_SUFFIX",
    "REST_DELTA_DATA_PATH_TEMPLATE",
    "REST_DELTA_DATA_SUFFIX",
    "REST_DELTA_SIGNATURES_SUFFIX",
    "REST_DIRS_SUFFIX",
    "REST_FILES_DOWNLOAD_SUFFIX",
    "REST_FILES_PERMISSIONS_SUFFIX",
    "REST_FILES_STREAMS_SUFFIX",
    "REST_FILES_STREAM_BLOCKS_SUFFIX",
    "REST_FILES_STREAM_COMMIT_SUFFIX",
    "REST_FILES_STREAM_READS_SUFFIX",
    "REST_FILES_STREAM_READ_BLOCKS_SUFFIX",
    "REST_FILES_STREAM_READ_MANIFEST_SUFFIX",
    "REST_FILES_STREAM_SUFFIX",
    "REST_FILES_SUFFIX",
    "REST_FILES_UPLOAD_STATUS_SUFFIX",
    "REST_HEALTH_PATH",
    "REST_MEMBERS_CLIENT_PATH_TEMPLATE",
    "REST_MEMBERS_CLIENT_SUFFIX",
    "REST_MEMBERS_SUFFIX",
    "REST_METRICS_PATH",
    "REST_OWNER_SUFFIX",
    "REST_PATH_TEMPLATES",
    "REST_PRESENCE_SUFFIX",
    "REST_SYMLINKS_SUFFIX",
    "REST_TIME_PATH",
    "REST_TOMBSTONES_SUFFIX",
    "WEBUI_PATH_PREFIX",
    "http_to_ws",
    "rest_bucket_base",
    "rest_bucket_path",
    "rest_bucket_template",
    "rest_buckets_url",
    "rest_delta_data_path",
    "rest_health_url",
    "rest_time_url",
    "rest_url",
]

REST_API_PREFIX = "/api/v1"

# Service-level endpoints.
REST_HEALTH_PATH = "/health"
REST_METRICS_PATH = "/metrics"
REST_TIME_PATH = f"{REST_API_PREFIX}/time"

# Prometheus text exposition content type, shared by every ``/metrics`` surface
# (the FastAPI server and the framework-free rendezvous responder) so the two
# cannot advertise different formats for the same body.
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

# Admin surface.
REST_ADMIN_BUCKETS_PATH = f"{REST_API_PREFIX}/admin/buckets"
REST_ADMIN_CLIENTS_PATH = f"{REST_API_PREFIX}/admin/clients"
REST_ADMIN_CLIENT_PATH = f"{REST_ADMIN_CLIENTS_PATH}/{{client_id}}"
REST_ADMIN_CLIENT_DISABLE_PATH = f"{REST_ADMIN_CLIENT_PATH}/disable"
REST_ADMIN_CLIENT_ENABLE_PATH = f"{REST_ADMIN_CLIENT_PATH}/enable"
REST_ADMIN_CLIENT_EXPIRY_PATH = f"{REST_ADMIN_CLIENT_PATH}/expiry"
REST_ADMIN_CLIENT_ROTATE_KEY_PATH = f"{REST_ADMIN_CLIENT_PATH}/rotate-key"
REST_ADMIN_CLIENT_ROLE_PATH = f"{REST_ADMIN_CLIENT_PATH}/role"
# Preserved versions of one bucket (ADR-0057): the remote form of
# ``hsync-server admin history list|restore``, for deployments without a shell.
REST_ADMIN_BUCKET_HISTORY_PATH = f"{REST_ADMIN_BUCKETS_PATH}/{{bucket}}/history"
REST_ADMIN_BUCKET_HISTORY_RESTORE_PATH = f"{REST_ADMIN_BUCKET_HISTORY_PATH}/{{entry_id}}/restore"

# Web admin console (ADR-0067): the SPA is served under WEBUI_PATH_PREFIX and
# logs in at REST_ADMIN_SESSION_PATH, which exchanges an admin token for the
# ADMIN_SESSION_COOKIE session. A state-changing request authenticated by that
# cookie must echo the session's CSRF token in HEADER_ADMIN_CSRF. A request the
# console sends on its own (a refresh while nobody uses it) carries
# HEADER_ADMIN_BACKGROUND: "1" and does not extend the session's idle lifetime.
WEBUI_PATH_PREFIX = "/admin"
REST_ADMIN_SESSION_PATH = f"{REST_API_PREFIX}/admin/session"
ADMIN_SESSION_COOKIE = "hsync_admin_session"
HEADER_ADMIN_CSRF = "X-HSYNC-CSRF"
HEADER_ADMIN_BACKGROUND = "X-HSYNC-Background"

# Operator views and actions behind the console (ADR-0067).
REST_ADMIN_OVERVIEW_PATH = f"{REST_API_PREFIX}/admin/overview"
REST_ADMIN_CONFIG_PATH = f"{REST_API_PREFIX}/admin/config"
REST_ADMIN_AUDIT_PATH = f"{REST_API_PREFIX}/admin/audit"
REST_ADMIN_ACTIVITY_PATH = f"{REST_API_PREFIX}/admin/activity"
REST_ADMIN_CONNECTIONS_PATH = f"{REST_API_PREFIX}/admin/connections"
REST_ADMIN_CONNECTION_PATH = f"{REST_ADMIN_CONNECTIONS_PATH}/{{bucket}}/{{cid}}"
REST_ADMIN_PRUNE_CONFLICTS_PATH = f"{REST_API_PREFIX}/admin/maintenance/prune-conflicts"
REST_ADMIN_PRUNE_BACKUPS_PATH = f"{REST_API_PREFIX}/admin/maintenance/prune-backups"
REST_ADMIN_HISTORY_PRUNE_PATH = f"{REST_API_PREFIX}/admin/maintenance/prune-history"
# Release check (ADR-0068): GET reads the last answer, POST asks GitHub now.
REST_ADMIN_UPDATE_PATH = f"{REST_API_PREFIX}/admin/update"
REST_ADMIN_UPDATE_CHECK_PATH = f"{REST_ADMIN_UPDATE_PATH}/check"

# Bucket surface: the collection path plus per-bucket suffixes.
REST_BUCKETS_PREFIX = f"{REST_API_PREFIX}/buckets"
REST_BUCKET_PATH_TEMPLATE = f"{REST_BUCKETS_PREFIX}/{{bucket}}"
REST_FILES_SUFFIX = "/files"
REST_FILES_DOWNLOAD_SUFFIX = "/files/download"
REST_FILES_PERMISSIONS_SUFFIX = "/files/permissions"
REST_FILES_UPLOAD_STATUS_SUFFIX = "/files/upload-status"
# Early-transfer sessions (ADR-0070): the collection, then one session.
REST_FILES_STREAMS_SUFFIX = "/files/streams"
REST_FILES_STREAM_SUFFIX = f"{REST_FILES_STREAMS_SUFFIX}/{{stream_id}}"
REST_FILES_STREAM_BLOCKS_SUFFIX = f"{REST_FILES_STREAM_SUFFIX}/blocks"
REST_FILES_STREAM_COMMIT_SUFFIX = f"{REST_FILES_STREAM_SUFFIX}/commit"
# Early downloads of those sessions (ADR-0071).
REST_FILES_STREAM_READS_SUFFIX = "/files/stream-reads"
REST_FILES_STREAM_READ_BLOCKS_SUFFIX = f"{REST_FILES_STREAM_READS_SUFFIX}/{{read_id}}/blocks"
REST_FILES_STREAM_READ_MANIFEST_SUFFIX = f"{REST_FILES_STREAM_READS_SUFFIX}/{{read_id}}/manifest"
REST_DIRS_SUFFIX = "/dirs"
REST_TOMBSTONES_SUFFIX = "/tombstones"
REST_MEMBERS_SUFFIX = "/members"
REST_MEMBERS_CLIENT_SUFFIX = "/members/{client_id}"
REST_OWNER_SUFFIX = "/owner"
REST_PRESENCE_SUFFIX = "/presence"
REST_SYMLINKS_SUFFIX = "/symlinks"
REST_DELTA_SIGNATURES_SUFFIX = "/files/delta/signatures"
REST_DELTA_APPLY_SUFFIX = "/files/delta/apply"
REST_DELTA_DATA_SUFFIX = "/files/delta/data/"

# Multi-parameter templates (the server registers these verbatim).
REST_MEMBERS_CLIENT_PATH_TEMPLATE = f"{REST_BUCKET_PATH_TEMPLATE}{REST_MEMBERS_CLIENT_SUFFIX}"
REST_DELTA_DATA_PATH_TEMPLATE = f"{REST_BUCKET_PATH_TEMPLATE}{REST_DELTA_DATA_SUFFIX}{{token}}"

# Realtime control-plane template: served by the server and the LAN master on
# the same listener. It is a WebSocket upgrade, so it is kept out of
# REST_PATH_TEMPLATES (the OpenAPI snapshot lists REST paths only).
REST_BUCKET_EVENTS_PATH_TEMPLATE = f"{REST_BUCKET_PATH_TEMPLATE}/events/{{cid}}"


def rest_bucket_base(bucket: str) -> str:
    """Return ``/api/v1/buckets/<bucket>``."""
    return f"{REST_BUCKETS_PREFIX}/{bucket}"


def rest_bucket_path(bucket: str, suffix: str) -> str:
    """Return ``/api/v1/buckets/<bucket><suffix>`` (see :data:`REST_FILES_SUFFIX`)."""
    return f"{rest_bucket_base(bucket)}{suffix}"


def rest_bucket_template(suffix: str) -> str:
    """Return the ``{bucket}`` route template for *suffix*."""
    return rest_bucket_path("{bucket}", suffix)


def rest_url(base_url: str, path: str) -> str:
    """Join *base_url* with a canonical REST *path*.

    Consumers: ``hsync-client`` and ``hsync-desktop`` build server/master
    request URLs here instead of concatenating ``/api/v1/...`` literals.
    """
    return f"{base_url.rstrip('/')}{path}"


def rest_health_url(base_url: str) -> str:
    """Return the server health-probe URL for *base_url*."""
    return rest_url(base_url, REST_HEALTH_PATH)


def rest_time_url(base_url: str) -> str:
    """Return the time-authority URL for *base_url*."""
    return rest_url(base_url, REST_TIME_PATH)


def rest_buckets_url(base_url: str) -> str:
    """Return the bucket-collection URL for *base_url*."""
    return rest_url(base_url, REST_BUCKETS_PREFIX)


def http_to_ws(url: str) -> str:
    """Return the WebSocket URL for an HTTP(S) *url*.

    Prefix slicing instead of ``re.sub(r"^http:", …)``: ``^`` without
    ``MULTILINE`` anchors at the string start, so ``startswith`` + a slice is
    exactly equivalent and avoids the regex engine on every URL derivation.
    Consumers: ``hsync-client`` events-URL derivation; ``hsync-desktop``
    capabilities/event probes.
    """
    if url.startswith("https:"):
        return "wss:" + url[6:]
    if url.startswith("http:"):
        return "ws:" + url[5:]
    return url


def rest_delta_data_path(bucket: str, token: str) -> str:
    """Return the delta literal-payload path for *bucket* / *token*."""
    return rest_bucket_path(bucket, f"{REST_DELTA_DATA_SUFFIX}{token}")


# Every concrete path template in the server REST surface. Kept as one literal
# set so tests/test_protocol_rest.py can compare it with the committed OpenAPI
# snapshot and fail on any drift.
REST_PATH_TEMPLATES = frozenset(
    {
        REST_HEALTH_PATH,
        REST_METRICS_PATH,
        REST_TIME_PATH,
        REST_ADMIN_BUCKETS_PATH,
        REST_ADMIN_BUCKET_HISTORY_PATH,
        REST_ADMIN_BUCKET_HISTORY_RESTORE_PATH,
        REST_ADMIN_CLIENTS_PATH,
        REST_ADMIN_CLIENT_PATH,
        REST_ADMIN_CLIENT_DISABLE_PATH,
        REST_ADMIN_CLIENT_ENABLE_PATH,
        REST_ADMIN_CLIENT_EXPIRY_PATH,
        REST_ADMIN_CLIENT_ROTATE_KEY_PATH,
        REST_ADMIN_CLIENT_ROLE_PATH,
        REST_ADMIN_SESSION_PATH,
        REST_ADMIN_OVERVIEW_PATH,
        REST_ADMIN_CONFIG_PATH,
        REST_ADMIN_AUDIT_PATH,
        REST_ADMIN_ACTIVITY_PATH,
        REST_ADMIN_CONNECTIONS_PATH,
        REST_ADMIN_CONNECTION_PATH,
        REST_ADMIN_PRUNE_CONFLICTS_PATH,
        REST_ADMIN_PRUNE_BACKUPS_PATH,
        REST_ADMIN_HISTORY_PRUNE_PATH,
        REST_ADMIN_UPDATE_PATH,
        REST_ADMIN_UPDATE_CHECK_PATH,
        REST_BUCKETS_PREFIX,
        REST_BUCKET_PATH_TEMPLATE,
        rest_bucket_template(REST_DIRS_SUFFIX),
        rest_bucket_template(REST_FILES_SUFFIX),
        rest_bucket_template(REST_FILES_DOWNLOAD_SUFFIX),
        rest_bucket_template(REST_FILES_PERMISSIONS_SUFFIX),
        rest_bucket_template(REST_FILES_UPLOAD_STATUS_SUFFIX),
        rest_bucket_template(REST_FILES_STREAMS_SUFFIX),
        rest_bucket_template(REST_FILES_STREAM_SUFFIX),
        rest_bucket_template(REST_FILES_STREAM_BLOCKS_SUFFIX),
        rest_bucket_template(REST_FILES_STREAM_COMMIT_SUFFIX),
        rest_bucket_template(REST_FILES_STREAM_READ_BLOCKS_SUFFIX),
        rest_bucket_template(REST_FILES_STREAM_READ_MANIFEST_SUFFIX),
        rest_bucket_template(REST_TOMBSTONES_SUFFIX),
        rest_bucket_template(REST_MEMBERS_SUFFIX),
        REST_MEMBERS_CLIENT_PATH_TEMPLATE,
        rest_bucket_template(REST_OWNER_SUFFIX),
        rest_bucket_template(REST_PRESENCE_SUFFIX),
        rest_bucket_template(REST_SYMLINKS_SUFFIX),
        rest_bucket_template(REST_DELTA_SIGNATURES_SUFFIX),
        rest_bucket_template(REST_DELTA_APPLY_SUFFIX),
        REST_DELTA_DATA_PATH_TEMPLATE,
    }
)
