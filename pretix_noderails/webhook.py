"""
Webhook signature verification.

NodeRails signs webhooks with HMAC-SHA256 over `${timestamp}.${rawBody}` and
sends two headers:
  - x-noderails-signature  (hex digest)
  - x-noderails-timestamp  (Unix seconds as a string)

Both headers and the raw request body must be passed in unchanged.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional

from .exceptions import NodeRailsSignatureError


SIGNATURE_HEADER = "x-noderails-signature"
TIMESTAMP_HEADER = "x-noderails-timestamp"
DJANGO_SIGNATURE_HEADER = "HTTP_X_NODERAILS_SIGNATURE"
DJANGO_TIMESTAMP_HEADER = "HTTP_X_NODERAILS_TIMESTAMP"

# Reject webhooks whose timestamp drifts more than this many seconds from now.
DEFAULT_REPLAY_WINDOW_SEC = 300


def compute_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    """Recreate the signature NodeRails sends. `raw_body` must be bytes."""
    if not isinstance(raw_body, (bytes, bytearray)):
        raise TypeError("raw_body must be bytes")
    signed_payload = f"{timestamp}.".encode("utf-8") + bytes(raw_body)
    return hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()


def verify_signature(
    *,
    secret: str,
    raw_body: bytes,
    signature_header: Optional[str],
    timestamp_header: Optional[str],
    replay_window_sec: int = DEFAULT_REPLAY_WINDOW_SEC,
    now: Optional[float] = None,
) -> None:
    """Verify a webhook signature. Raises NodeRailsSignatureError on failure."""
    if not secret:
        raise NodeRailsSignatureError("Webhook secret is not configured")
    if not signature_header or not timestamp_header:
        raise NodeRailsSignatureError("Missing webhook signature headers")

    try:
        ts = int(timestamp_header)
    except (TypeError, ValueError) as exc:
        raise NodeRailsSignatureError("Invalid timestamp header") from exc

    current = float(now if now is not None else time.time())
    if abs(current - ts) > replay_window_sec:
        raise NodeRailsSignatureError("Webhook timestamp outside the replay window")

    expected = compute_signature(secret, str(ts), raw_body)
    if not hmac.compare_digest(expected, signature_header):
        raise NodeRailsSignatureError("Webhook signature mismatch")
