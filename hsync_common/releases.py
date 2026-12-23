# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Release discovery: which version a project's newest GitHub release carries.

The newest release is read from the project's ``…/releases/latest`` redirect,
whose final URL ends on ``…/releases/tag/<tag>``: no GitHub API (60
unauthenticated requests per hour and IP), no token, no query identifier, and
GitHub resolves ``latest`` to the newest **non-prerelease** only. ``install.sh``
relies on the same redirect.

Discovery only: nothing here downloads or runs an artifact (ADR-0048, ADR-0068).

Consumers: ``hsync-desktop`` (``hsync_desktop.updates``), ``hsync-server``
(``hsync_server.update_check``).
"""

from __future__ import annotations

from http.client import HTTPException
from urllib.request import Request, urlopen

__all__ = ["fetch_latest_release", "is_newer", "parse_version", "tag_from_release_url"]

_RELEASES_TAG_MARKER = "/releases/tag/"


def parse_version(text: str) -> tuple[int, ...] | None:
    """Parse ``v1.2.3`` (or ``1.2.3-rc1``) into a comparable tuple, or None.

    Build metadata and pre-release suffixes are dropped. Anything that is not a
    dotted integer sequence is rejected instead of guessed.
    """
    base = text.strip().lstrip("vV").split("+", 1)[0].split("-", 1)[0]
    parts = base.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _split_semver(text: str) -> tuple[tuple[int, ...], tuple[str, ...]] | None:
    """Split ``v1.2.3-rc.1+build`` into (release numbers, prerelease identifiers)."""
    base = text.strip().lstrip("vV").split("+", 1)[0]
    release, _sep, prerelease = base.partition("-")
    parts = release.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    identifiers = tuple(prerelease.split(".")) if prerelease else ()
    return tuple(int(part) for part in parts), identifiers


def _compare_prerelease(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    """SemVer §11 precedence for two prerelease identifier lists.

    A release without a prerelease outranks one with it, numeric identifiers
    compare numerically and rank below alphanumeric ones, and a shorter list
    that is a prefix of a longer one ranks lower (``1.0.0-alpha < 1.0.0-alpha.1``).
    """
    if not left and not right:
        return 0
    if not left:
        return 1
    if not right:
        return -1
    for left_id, right_id in zip(left, right, strict=False):
        left_numeric = left_id.isdigit()
        right_numeric = right_id.isdigit()
        if left_numeric and right_numeric:
            if int(left_id) != int(right_id):
                return 1 if int(left_id) > int(right_id) else -1
        elif left_numeric != right_numeric:
            # Numeric identifiers always have lower precedence.
            return 1 if right_numeric else -1
        elif left_id != right_id:
            return 1 if left_id > right_id else -1
    if len(left) == len(right):
        return 0
    return 1 if len(left) > len(right) else -1


def is_newer(current: str, latest: str) -> bool:
    """True when *latest* is a strictly newer release than *current*.

    Full SemVer precedence, prerelease included: a final release outranks its
    own prereleases (``1.1.0 > 1.1.0-beta.1``), so an installation running a
    beta is offered the final release it is waiting for.

    Unparseable input is never reported as an update: a malformed tag must not
    announce a new version.
    """
    current_split = _split_semver(current)
    latest_split = _split_semver(latest)
    if current_split is None or latest_split is None:
        return False
    current_parts, current_pre = current_split
    latest_parts, latest_pre = latest_split
    width = max(len(current_parts), len(latest_parts))
    current_padded = current_parts + (0,) * (width - len(current_parts))
    latest_padded = latest_parts + (0,) * (width - len(latest_parts))
    if latest_padded != current_padded:
        return latest_padded > current_padded
    return _compare_prerelease(latest_pre, current_pre) > 0


def tag_from_release_url(url: str) -> str | None:
    """Return the release tag from a ``…/releases/tag/<tag>`` URL, or None."""
    index = url.find(_RELEASES_TAG_MARKER)
    if index < 0:
        return None
    tag = url[index + len(_RELEASES_TAG_MARKER) :].split("/", 1)[0]
    tag = tag.split("?", 1)[0].split("#", 1)[0]
    return tag or None


def fetch_latest_release(latest_url: str, timeout: float) -> str | None:
    """Return the version (``1.2.3``) the ``releases/latest`` redirect lands on, or None.

    *latest_url* must be a pinned constant of the caller, never built from
    remote data. Blocking: run it off the event loop or the UI thread. Returns
    None on any failure (offline, timeout, proxy error, no release yet, or a
    redirect that does not end on a parseable release tag), so callers decide
    whether a failure is worth reporting.
    """
    try:
        request = Request(latest_url, method="HEAD")
        with urlopen(request, timeout=timeout) as response:
            final_url = response.geturl()
    except (OSError, ValueError, HTTPException):
        return None
    tag = tag_from_release_url(final_url)
    if tag is None:
        return None
    parsed = parse_version(tag)
    if parsed is None:
        return None
    return ".".join(str(part) for part in parsed)
