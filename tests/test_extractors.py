"""Tests for the small payload extractor helpers in views.py.

These are runnable without Pretix because the helpers don't import Django.
"""
from __future__ import annotations

import sys
import types

import pytest


@pytest.fixture(autouse=True)
def _stub_django(monkeypatch):
    """Provide minimal stand-ins so `pretix_noderails.views` can import without a real Pretix install."""
    if "django" in sys.modules:
        return

    django = types.ModuleType("django")
    http = types.ModuleType("django.http")
    for name in ("HttpRequest", "HttpResponse", "HttpResponseBadRequest", "JsonResponse"):
        setattr(http, name, type(name, (), {}))
    views = types.ModuleType("django.views")
    decorators = types.ModuleType("django.views.decorators")
    csrf = types.ModuleType("django.views.decorators.csrf")
    csrf.csrf_exempt = lambda fn: fn
    httpmod = types.ModuleType("django.views.decorators.http")
    httpmod.require_POST = lambda fn: fn

    pretix = types.ModuleType("pretix")
    pretix_base = types.ModuleType("pretix.base")
    pretix_models = types.ModuleType("pretix.base.models")

    class _StubModel:
        objects = types.SimpleNamespace(filter=lambda **kw: types.SimpleNamespace(order_by=lambda *a: []))

        PAYMENT_STATE_CONFIRMED = "confirmed"
        PAYMENT_STATE_REFUNDED = "refunded"
        REFUND_STATE_DONE = "done"

    pretix_models.Event = _StubModel
    pretix_models.OrderPayment = _StubModel
    pretix_models.OrderRefund = _StubModel

    for mod_name, mod in [
        ("django", django),
        ("django.http", http),
        ("django.views", views),
        ("django.views.decorators", decorators),
        ("django.views.decorators.csrf", csrf),
        ("django.views.decorators.http", httpmod),
        ("pretix", pretix),
        ("pretix.base", pretix_base),
        ("pretix.base.models", pretix_models),
    ]:
        sys.modules.setdefault(mod_name, mod)


def test_extract_session_id_top_level():
    from pretix_noderails.views import _extract_session_id

    assert _extract_session_id({"checkoutSessionId": "cs_1"}) == "cs_1"
    assert _extract_session_id({"sessionId": "cs_2"}) == "cs_2"


def test_extract_session_id_from_intent():
    from pretix_noderails.views import _extract_session_id

    assert _extract_session_id({"paymentIntent": {"checkoutSessionId": "cs_3"}}) == "cs_3"


def test_extract_session_id_missing():
    from pretix_noderails.views import _extract_session_id

    assert _extract_session_id({}) == ""
    assert _extract_session_id({"foo": "bar"}) == ""


def test_extract_intent_id_variants():
    from pretix_noderails.views import _extract_intent_id

    assert _extract_intent_id({"paymentIntentId": "pi_1"}) == "pi_1"
    assert _extract_intent_id({"paymentIntent": {"id": "pi_2"}}) == "pi_2"
    assert _extract_intent_id({"payment_intent": {"id": "pi_3"}}) == "pi_3"
    assert _extract_intent_id({}) == ""


def test_extract_refund_id_variants():
    from pretix_noderails.views import _extract_refund_id

    assert _extract_refund_id({"refundId": "ref_1"}) == "ref_1"
    assert _extract_refund_id({"refund_id": "ref_2"}) == "ref_2"
    assert _extract_refund_id({"refund": {"id": "ref_3"}}) == "ref_3"
    assert _extract_refund_id({"id": "ref_4"}) == "ref_4"
    assert _extract_refund_id({}) == ""
