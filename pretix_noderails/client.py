"""
Thin HTTP client for the NodeRails REST API.

Designed to be replaceable: all NodeRails network access goes through this
class, so swapping providers later only touches one file.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Mapping, Optional

import requests

from .exceptions import NodeRailsApiError, NodeRailsConfigError

logger = logging.getLogger(__name__)


DEFAULT_TIMEOUT_SEC = 10
DEFAULT_BASE_URL = "https://api.noderails.com"


class NodeRailsClient:
    """Server-side client for the NodeRails REST API.

    All methods raise NodeRailsApiError on non-2xx responses.
    """

    def __init__(
        self,
        api_key: str,
        base_url: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_SEC,
        session: Optional[requests.Session] = None,
    ):
        if not api_key:
            raise NodeRailsConfigError("NodeRails API key is required")
        self.api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self._session = session or requests.Session()

    # ── Public API ────────────────────────────────────────────────

    def create_checkout_session(
        self,
        *,
        app_id: str,
        success_url: str,
        cancel_url: str,
        items: list,
        metadata: Optional[Mapping[str, Any]] = None,
        expires_in_minutes: int = 30,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """POST /checkout-sessions — creates a NodeRails checkout session."""
        payload: Dict[str, Any] = {
            "appId": app_id,
            "mode": "PAYMENT",
            "successUrl": success_url,
            "cancelUrl": cancel_url,
            "expiresInMinutes": expires_in_minutes,
            "items": items,
        }
        if metadata:
            payload["metadata"] = dict(metadata)

        return self._request(
            "POST",
            "/checkout-sessions",
            json=payload,
            idempotency_key=idempotency_key or str(uuid.uuid4()),
        )

    def get_checkout_session_public(self, session_id: str) -> Dict[str, Any]:
        """GET /checkout-sessions/public/:id — public read (no auth required)."""
        return self._request(
            "GET",
            f"/checkout-sessions/public/{session_id}",
            authenticated=False,
        )

    def refund_payment_intent(
        self,
        intent_id: str,
        reason: str,
        *,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """POST /payments/intents/:id/refund — initiates a refund."""
        return self._request(
            "POST",
            f"/payments/intents/{intent_id}/refund",
            json={"reason": reason},
            idempotency_key=idempotency_key or str(uuid.uuid4()),
        )

    # ── Internals ─────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Optional[Mapping[str, Any]] = None,
        idempotency_key: Optional[str] = None,
        authenticated: bool = True,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers: Dict[str, str] = {"Accept": "application/json"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        if json is not None:
            headers["Content-Type"] = "application/json"

        try:
            response = self._session.request(
                method,
                url,
                json=json,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.warning("NodeRails network error: %s %s — %s", method, path, exc)
            raise NodeRailsApiError(f"NodeRails network error: {exc}") from exc

        body_text = response.text or ""
        if response.status_code >= 400:
            logger.warning(
                "NodeRails API error: %s %s -> %s %s",
                method,
                path,
                response.status_code,
                body_text[:500],
            )
            raise NodeRailsApiError(
                f"NodeRails API error {response.status_code}",
                status_code=response.status_code,
                body=body_text,
            )

        if not body_text:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise NodeRailsApiError("NodeRails returned non-JSON body", body=body_text) from exc

        # NodeRails wraps every response in `{ data: ... }`
        if isinstance(data, dict) and "data" in data:
            inner = data["data"]
            return inner if isinstance(inner, dict) else {"data": inner}
        return data
