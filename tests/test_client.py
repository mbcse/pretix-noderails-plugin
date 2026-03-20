"""Unit tests for the NodeRails HTTP client."""
from __future__ import annotations

import json

import pytest
import responses

from pretix_noderails.client import NodeRailsClient
from pretix_noderails.exceptions import NodeRailsApiError, NodeRailsConfigError


BASE = "https://api.example.com"


def _make() -> NodeRailsClient:
    return NodeRailsClient(api_key="sk_test_xyz", base_url=BASE)


def test_constructor_requires_api_key():
    with pytest.raises(NodeRailsConfigError):
        NodeRailsClient(api_key="", base_url=BASE)


@responses.activate
def test_create_checkout_session_sends_expected_request():
    responses.add(
        responses.POST,
        f"{BASE}/checkout-sessions",
        json={"data": {"id": "cs_123", "status": "OPEN"}},
        status=201,
    )
    client = _make()
    out = client.create_checkout_session(
        app_id="app_1",
        success_url="https://t.example/ok",
        cancel_url="https://t.example/cancel",
        items=[{"name": "Ticket", "amount": "100.00", "currency": "USD", "quantity": 1}],
        metadata={"pretix_event_slug": "demo"},
        idempotency_key="idem-1",
    )
    assert out["id"] == "cs_123"
    sent = responses.calls[0].request
    assert sent.headers["Authorization"] == "Bearer sk_test_xyz"
    assert sent.headers["Idempotency-Key"] == "idem-1"
    assert sent.headers["Content-Type"] == "application/json"
    body = json.loads(sent.body)
    assert body["appId"] == "app_1"
    assert body["mode"] == "PAYMENT"
    assert body["items"][0]["amount"] == "100.00"
    assert body["metadata"]["pretix_event_slug"] == "demo"


@responses.activate
def test_get_checkout_session_public_does_not_send_auth():
    responses.add(
        responses.GET,
        f"{BASE}/checkout-sessions/public/cs_123",
        json={"id": "cs_123", "status": "COMPLETE", "paymentIntent": {"id": "pi_1", "status": "AUTHORIZED"}},
        status=200,
    )
    client = _make()
    out = client.get_checkout_session_public("cs_123")
    assert out["status"] == "COMPLETE"
    assert out["paymentIntent"]["status"] == "AUTHORIZED"
    sent = responses.calls[0].request
    assert "Authorization" not in sent.headers


@responses.activate
def test_refund_payment_intent():
    responses.add(
        responses.POST,
        f"{BASE}/payments/intents/pi_1/refund",
        json={"data": {"id": "ref_1", "status": "PENDING"}},
        status=200,
    )
    client = _make()
    out = client.refund_payment_intent("pi_1", reason="customer requested", idempotency_key="ref-key-1")
    assert out["id"] == "ref_1"
    sent = responses.calls[0].request
    assert sent.headers["Idempotency-Key"] == "ref-key-1"
    body = json.loads(sent.body)
    assert body == {"reason": "customer requested"}


@responses.activate
def test_api_error_raises():
    responses.add(
        responses.POST,
        f"{BASE}/checkout-sessions",
        json={"error": "boom"},
        status=500,
    )
    client = _make()
    with pytest.raises(NodeRailsApiError) as exc:
        client.create_checkout_session(
            app_id="app_1",
            success_url="https://t.example/ok",
            cancel_url="https://t.example/c",
            items=[{"name": "T", "amount": "1.00", "currency": "USD", "quantity": 1}],
        )
    assert exc.value.status_code == 500


@responses.activate
def test_unwraps_data_envelope_when_present():
    responses.add(
        responses.GET,
        f"{BASE}/checkout-sessions/public/cs_2",
        json={"data": {"id": "cs_2", "status": "OPEN"}},
        status=200,
    )
    out = _make().get_checkout_session_public("cs_2")
    assert out == {"id": "cs_2", "status": "OPEN"}


@responses.activate
def test_passes_through_when_no_data_envelope():
    responses.add(
        responses.GET,
        f"{BASE}/checkout-sessions/public/cs_3",
        json={"id": "cs_3", "status": "OPEN"},
        status=200,
    )
    out = _make().get_checkout_session_public("cs_3")
    assert out == {"id": "cs_3", "status": "OPEN"}
