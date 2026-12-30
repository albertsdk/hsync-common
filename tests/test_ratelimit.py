"""Tests for hsync_common.ratelimit (the shared token-bucket limiter)."""

from __future__ import annotations

import pytest

from hsync_common.ratelimit import KeyedCounter, TokenBucketLimiter


def test_keyed_counter_refuses_past_the_limit_of_one_key_only() -> None:
    slots = KeyedCounter()
    assert [slots.acquire("a", 2) for _ in range(3)] == [True, True, False]
    assert slots.acquire("b", 2) is True
    assert (slots.count("a"), slots.count("b")) == (2, 1)


def test_keyed_counter_without_a_limit_always_admits() -> None:
    slots = KeyedCounter()
    assert all(slots.acquire("a") for _ in range(100))
    assert slots.count("a") == 100


def test_keyed_counter_forgets_a_key_that_holds_nothing() -> None:
    slots = KeyedCounter()
    slots.acquire("a")
    slots.release("a")
    slots.release("a")
    assert (len(slots), slots.count("a")) == (0, 0)
    assert slots.acquire("a", 1) is True


def test_allow_burst_then_refill_on_injected_clock() -> None:
    limiter = TokenBucketLimiter(capacity=2, refill=1.0, window=1.0)
    assert limiter.allow("k", now=0.0) is True
    assert limiter.allow("k", now=0.0) is True
    assert limiter.allow("k", now=0.0) is False
    assert limiter.allow("k", now=1.0) is True
    assert limiter.retry_after("k", now=1.1) >= 1


def test_has_tokens_peeks_without_consuming() -> None:
    limiter = TokenBucketLimiter(capacity=1, refill=1.0, window=1.0)
    assert limiter.has_tokens("k", now=0.0) is True
    assert limiter.allow("k", now=0.0) is True
    assert limiter.has_tokens("k", now=0.0) is False
    assert limiter.has_tokens("k", now=1.0) is True


def test_max_keys_evicts_least_recently_used() -> None:
    limiter = TokenBucketLimiter(capacity=1, refill=1.0, window=1.0, max_keys=2)
    assert limiter.allow("a", now=0.0) is True
    assert limiter.allow("b", now=0.0) is True
    assert limiter.allow("c", now=0.0) is True  # evicts the LRU key "a"
    assert len(limiter._buckets) == 2
    assert "a" not in limiter._buckets
    # the evicted key starts fresh (decision-neutral: it had refilled by now)
    assert limiter.has_tokens("a", now=0.0) is True


def test_max_keys_eviction_protects_a_recently_used_key() -> None:
    limiter = TokenBucketLimiter(capacity=2, refill=1.0, window=1.0, max_keys=2)
    assert limiter.allow("a", now=0.0) is True
    assert limiter.allow("b", now=0.0) is True
    assert limiter.allow("a", now=0.0) is True  # "a" becomes most-recently-used
    assert limiter.allow("c", now=0.0) is True  # evicts the LRU key "b", not "a"
    assert "b" not in limiter._buckets
    assert "a" in limiter._buckets and "c" in limiter._buckets


def test_evict_stale_drops_fully_refilled_buckets() -> None:
    limiter = TokenBucketLimiter(capacity=1, refill=1.0, window=1.0)
    assert limiter.allow("k", now=100.0) is True
    assert limiter.evict_stale(now=100.5) == 0  # too recent
    assert limiter.evict_stale(now=101.0) == 1  # refilled → decision-neutral drop
    assert limiter.has_tokens("k", now=101.0) is True


def test_refund_returns_one_token_and_caps_at_capacity() -> None:
    """``refund`` is the inverse of ``allow`` (the TCP relay exemption seam)."""
    limiter = TokenBucketLimiter(capacity=1, refill=0.001, window=1.0)
    assert limiter.allow("k", now=0.0) is True
    assert limiter.allow("k", now=0.0) is False  # burst spent, no refill yet
    limiter.refund("k")
    assert limiter.allow("k", now=0.0) is True  # the token came back
    # A refund can never raise the bucket above capacity.
    limiter.refund("k")
    limiter.refund("k")
    assert limiter.allow("k", now=0.0) is True
    assert limiter.allow("k", now=0.0) is False  # still exactly one token
    # An unknown key is a no-op (no bucket is created).
    limiter.refund("missing")
    assert "missing" not in limiter._buckets


def test_invalid_parameters_are_rejected() -> None:
    with pytest.raises(ValueError):
        TokenBucketLimiter(capacity=0, refill=1.0)
    with pytest.raises(ValueError):
        TokenBucketLimiter(capacity=1, refill=0.0)
    with pytest.raises(ValueError):
        TokenBucketLimiter(capacity=1, refill=1.0, max_keys=0)
