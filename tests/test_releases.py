# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""Release discovery: version parsing, SemVer precedence and the redirect lookup."""

from __future__ import annotations

import pytest

from hsync_common import releases

LATEST_URL = "https://github.com/albertsdk/hsync-desktop/releases/latest"
RELEASE_URL = "https://github.com/albertsdk/hsync-desktop/releases/tag/v1.0.12"


class _Response:
    """Minimal urlopen() stand-in exposing the final URL of the redirect."""

    def __init__(self, url: str) -> None:
        self._url = url

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.0.11", (1, 0, 11)),
        ("v1.2.3", (1, 2, 3)),
        ("V1.2.3", (1, 2, 3)),
        (" 1.0.12 ", (1, 0, 12)),
        ("1.0.12-rc1", (1, 0, 12)),
        ("1.0.12+build.7", (1, 0, 12)),
        ("1.2.3.4", (1, 2, 3, 4)),
        ("", None),
        ("v", None),
        ("1..2", None),
        ("1.0.x", None),
        ("latest", None),
    ],
)
def test_parse_version_accepts_tags_and_rejects_garbage(text, expected):
    assert releases.parse_version(text) == expected


@pytest.mark.parametrize(
    ("current", "latest", "expected"),
    [
        ("1.0.11", "1.0.12", True),
        ("1.0.11", "1.1.0", True),
        ("1.0.11", "2.0.0", True),
        ("1.0.11", "1.0.11", False),
        ("1.0.12", "1.0.11", False),
        ("1.0", "1.0.0", False),
        ("1.0.9", "1.0.10", True),
        ("1.0.11", "v1.0.12", True),
        ("1.0.11", "1.0.12-rc1", True),
        # A malformed tag must never be reported as an update.
        ("1.0.11", "", False),
        ("1.0.11", "latest", False),
        ("", "1.0.12", False),
    ],
)
def test_is_newer_compares_numerically(current, latest, expected):
    assert releases.is_newer(current, latest) is expected


@pytest.mark.parametrize(
    ("current", "latest", "expected"),
    [
        # A final release outranks its own prereleases: a machine running a beta
        # must be offered the release it is waiting for.
        ("1.1.0-beta.1", "1.1.0", True),
        ("1.1.0-rc.1", "1.1.0", True),
        ("1.1.0", "1.1.0-beta.1", False),
        # SemVer §11 identifier ordering.
        ("1.1.0-beta.1", "1.1.0-beta.2", True),
        ("1.1.0-beta.2", "1.1.0-beta.11", True),
        ("1.1.0-alpha", "1.1.0-alpha.1", True),
        ("1.1.0-alpha.beta", "1.1.0-beta", True),
        ("1.1.0-beta", "1.1.0-alpha.beta", False),
        # A newer prerelease of a newer release still wins.
        ("1.1.0-beta.1", "1.2.0-alpha.1", True),
        # Build metadata is ignored.
        ("1.1.0+build.1", "1.1.0+build.2", False),
        # Same release, same prerelease: not an update.
        ("1.1.0-beta.1", "1.1.0-beta.1", False),
    ],
)
def test_is_newer_orders_prereleases_per_semver(current, latest, expected):
    assert releases.is_newer(current, latest) is expected


def test_fetch_reads_the_tag_from_the_redirect_target(monkeypatch):
    monkeypatch.setattr(releases, "urlopen", lambda *_a, **_k: _Response(RELEASE_URL))
    assert releases.fetch_latest_release(LATEST_URL, 5.0) == "1.0.12"


@pytest.mark.parametrize(
    "final_url",
    [
        "https://github.com/albertsdk/hsync-desktop/releases",  # no release yet
        "https://github.com/albertsdk/hsync-desktop",  # unexpected redirect
        "https://github.com/albertsdk/hsync-desktop/releases/tag/",  # empty tag
        "https://github.com/albertsdk/hsync-desktop/releases/tag/nightly",  # unparseable
    ],
)
def test_fetch_returns_none_without_a_parseable_release_tag(monkeypatch, final_url):
    monkeypatch.setattr(releases, "urlopen", lambda *_a, **_k: _Response(final_url))
    assert releases.fetch_latest_release(LATEST_URL, 5.0) is None


@pytest.mark.parametrize("error", [OSError("offline"), TimeoutError(), ValueError("bad url")])
def test_fetch_returns_none_on_network_failures(monkeypatch, error):
    def boom(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(releases, "urlopen", boom)
    assert releases.fetch_latest_release(LATEST_URL, 5.0) is None


def test_fetch_asks_the_given_url_with_a_head_request(monkeypatch):
    seen: list[tuple[str, str, float]] = []

    def fake_urlopen(request, *_a, timeout, **_k):
        seen.append((request.full_url, request.get_method(), timeout))
        return _Response(RELEASE_URL)

    monkeypatch.setattr(releases, "urlopen", fake_urlopen)
    releases.fetch_latest_release(LATEST_URL, 3.0)
    assert seen == [(LATEST_URL, "HEAD", 3.0)]
