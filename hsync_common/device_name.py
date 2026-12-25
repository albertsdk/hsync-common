# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Human-readable device names: the shared grammar and the host-derived default.

A device name is a **display label** attached to a CID. It is chosen by the
user, travels only on admitted sessions (never in discovery records) and is not
unique: identity, trust, election and lookups always use the CID.

Stdlib-only, because the CLI imports it on its startup fast path. The grammar is
an explicit code-point list rather than Unicode categories, so Python and Kotlin
runtimes with different Unicode tables accept exactly the same names.

Consumers: ``hsync-client`` (setting, handshake, roster), ``hsync-server``
(connection list), ``hsync-desktop`` (name fields), ``hsync-android`` (Kotlin
mirror ``DeviceName``), shared fixtures/tests.
"""

from __future__ import annotations

import re
import socket
import unicodedata

from hsync_common.ids import short_cid

__all__ = [
    "DEVICE_NAME_FALLBACK",
    "DEVICE_NAME_MAX_LENGTH",
    "default_device_name",
    "device_display_name",
    "is_valid_device_name",
    "normalize_device_name",
    "sanitize_device_name",
]

#: Maximum length in Unicode code points.
DEVICE_NAME_MAX_LENGTH = 64

#: Used when the host has no usable name.
DEVICE_NAME_FALLBACK = "hsync"

# Characters that could forge a log line, hide inside a name or reorder the text
# around it: controls, soft hyphen, zero-width and bidirectional formatting,
# line/paragraph separators, BOM, surrogates, interlinear anchors and tags.
_FORBIDDEN = re.compile(
    "[\\x00-\\x1f\\x7f-\\x9f\\xad\\u061c\\u180e\\u200b-\\u200f\\u2028-\\u202e"
    "\\u2060-\\u206f\\ud800-\\udfff\\ufeff\\ufff9-\\ufffb\\U000e0000-\\U000e007f]"
)


def is_valid_device_name(value: object) -> bool:
    """Return True when *value* is a well-formed name as received from a peer."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= DEVICE_NAME_MAX_LENGTH
        and value == value.strip()
        and _FORBIDDEN.search(value) is None
    )


def normalize_device_name(value: str) -> str:
    """Return the canonical form of a name typed by the user.

    Composes to NFC and collapses whitespace runs.

    Raises:
        ValueError: when the result is empty, too long or holds a forbidden
            character.
    """
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not name:
        raise ValueError("the device name must not be empty")
    if len(name) > DEVICE_NAME_MAX_LENGTH:
        raise ValueError(f"the device name must be at most {DEVICE_NAME_MAX_LENGTH} characters")
    if not is_valid_device_name(name):
        raise ValueError("the device name must not contain control or invisible characters")
    return name


def sanitize_device_name(value: str) -> str | None:
    """Reduce a system-provided name to a valid one, or ``None`` when nothing is left."""
    spaced = " ".join(unicodedata.normalize("NFC", value).split())
    cleaned = " ".join(_FORBIDDEN.sub("", spaced).split())
    return cleaned[:DEVICE_NAME_MAX_LENGTH].strip() or None


def default_device_name() -> str:
    """Return the host name without its domain, the name of an unnamed device."""
    try:
        host = socket.gethostname()
    except OSError:
        host = ""
    return sanitize_device_name(host.split(".", 1)[0]) or DEVICE_NAME_FALLBACK


def device_display_name(cid: str, name: str | None, *, ambiguous: bool = False) -> str:
    """Return the text a front-end shows for a device.

    The short CID stands in for a missing name and, when *ambiguous*, follows a
    name another visible device also uses. Consumers: ``hsync-client`` (CLI
    listings), ``hsync-desktop`` (roster).
    """
    if not name:
        return short_cid(cid)
    return f"{name} · {short_cid(cid)}" if ambiguous and name != short_cid(cid) else name
