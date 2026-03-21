"""Unit tests for the HMAC webhook signature verification helper."""
from __future__ import annotations

import time

import pytest

from pretix_noderails.exceptions import NodeRailsSignatureError
from pretix_noderails.webhook import (
    DEFAULT_REPLAY_WINDOW_SEC,
    compute_signature,
    verify_signature,
)


SECRET = "whsec_test_0123456789abcdef"
BODY = b'{"event":"payment.authorized","data":{"paymentIntentId":"pi_123"}}'


def _ts() -> str:
    return str(int(time.time()))


def test_compute_signature_is_deterministic():
    ts = "1700000000"
    a = compute_signature(SECRET, ts, BODY)
    b = compute_signature(SECRET, ts, BODY)
    assert a == b
    assert len(a) == 64  # sha256 hex


def test_compute_signature_changes_with_inputs():
    ts = "1700000000"
    base = compute_signature(SECRET, ts, BODY)
    assert compute_signature(SECRET, "1700000001", BODY) != base
    assert compute_signature(SECRET + "x", ts, BODY) != base
    assert compute_signature(SECRET, ts, BODY + b"x") != base


def test_compute_signature_rejects_str_body():
    with pytest.raises(TypeError):
        compute_signature(SECRET, "1700000000", "not-bytes")  # type: ignore[arg-type]


def test_verify_signature_happy_path():
    ts = _ts()
    sig = compute_signature(SECRET, ts, BODY)
    verify_signature(secret=SECRET, raw_body=BODY, signature_header=sig, timestamp_header=ts)


def test_verify_signature_rejects_missing_secret():
    ts = _ts()
    sig = compute_signature(SECRET, ts, BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(secret="", raw_body=BODY, signature_header=sig, timestamp_header=ts)


def test_verify_signature_rejects_missing_headers():
    ts = _ts()
    sig = compute_signature(SECRET, ts, BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(secret=SECRET, raw_body=BODY, signature_header=None, timestamp_header=ts)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(secret=SECRET, raw_body=BODY, signature_header=sig, timestamp_header=None)


def test_verify_signature_rejects_tampered_body():
    ts = _ts()
    sig = compute_signature(SECRET, ts, BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(
            secret=SECRET,
            raw_body=BODY + b"!",
            signature_header=sig,
            timestamp_header=ts,
        )


def test_verify_signature_rejects_wrong_secret():
    ts = _ts()
    sig = compute_signature(SECRET, ts, BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(
            secret=SECRET + "evil",
            raw_body=BODY,
            signature_header=sig,
            timestamp_header=ts,
        )


def test_verify_signature_rejects_replay_outside_window():
    stale_ts = str(int(time.time()) - DEFAULT_REPLAY_WINDOW_SEC - 5)
    sig = compute_signature(SECRET, stale_ts, BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(
            secret=SECRET,
            raw_body=BODY,
            signature_header=sig,
            timestamp_header=stale_ts,
        )


def test_verify_signature_accepts_within_window():
    ts = str(int(time.time()) - 60)
    sig = compute_signature(SECRET, ts, BODY)
    verify_signature(secret=SECRET, raw_body=BODY, signature_header=sig, timestamp_header=ts)


def test_verify_signature_rejects_garbage_timestamp():
    sig = compute_signature(SECRET, "1700000000", BODY)
    with pytest.raises(NodeRailsSignatureError):
        verify_signature(
            secret=SECRET,
            raw_body=BODY,
            signature_header=sig,
            timestamp_header="not-a-number",
        )
