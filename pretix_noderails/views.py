"""
Inbound webhook receiver and admin status-refresh view.

The webhook URL is registered as an event-scoped Pretix URL pattern, so the
full path looks like:

    /<organizer>/<event>/noderails/webhook/

NodeRails should be configured (in the merchant dashboard) with a webhook
pointing at exactly that URL, subscribed to:
  - payment.authorized
  - payment.captured
  - payment.refunded
"""
from __future__ import annotations

import json
import logging

from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from pretix.base.models import Event, OrderPayment, OrderRefund

from .client import NodeRailsClient
from .exceptions import NodeRailsApiError, NodeRailsSignatureError
from .webhook import (
    DJANGO_SIGNATURE_HEADER,
    DJANGO_TIMESTAMP_HEADER,
    verify_signature,
)

logger = logging.getLogger(__name__)


PAID_EVENTS = ("payment.authorized", "payment.captured")
REFUND_EVENTS = ("payment.refunded",)


def _provider(event: Event):
    """Return the configured NodeRails provider instance for the event."""
    from .payment import NodeRailsPay

    return NodeRailsPay(event)


def _extract_session_id(payload: dict) -> str:
    """Best-effort extraction of the checkout-session id from a webhook payload."""
    if not isinstance(payload, dict):
        return ""
    for key in ("checkoutSessionId", "sessionId"):
        if payload.get(key):
            return str(payload[key])
    intent = payload.get("paymentIntent") or payload.get("payment_intent") or {}
    if isinstance(intent, dict):
        for key in ("checkoutSessionId", "sessionId"):
            if intent.get(key):
                return str(intent[key])
    return ""


def _extract_intent_id(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    if payload.get("paymentIntentId"):
        return str(payload["paymentIntentId"])
    intent = payload.get("paymentIntent") or payload.get("payment_intent") or {}
    if isinstance(intent, dict) and intent.get("id"):
        return str(intent["id"])
    return ""


def _extract_refund_id(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("refundId", "refund_id", "id"):
        if payload.get(key):
            return str(payload[key])
    refund = payload.get("refund") or {}
    if isinstance(refund, dict) and refund.get("id"):
        return str(refund["id"])
    return ""


def _find_payment(event: Event, session_id: str, intent_id: str):
    """Locate the OrderPayment matching this webhook."""
    from .payment import NodeRailsPay

    qs = OrderPayment.objects.filter(
        order__event=event,
        provider=NodeRailsPay.identifier,
    ).order_by("-pk")
    for payment in qs[:200]:
        info = payment.info_data or {}
        if intent_id and info.get("payment_intent_id") == intent_id:
            return payment
        if session_id and info.get("session_id") == session_id:
            return payment
    return None


def _find_refund(event: Event, refund_id: str, intent_id: str):
    from .payment import NodeRailsPay

    qs = OrderRefund.objects.filter(
        order__event=event,
        provider=NodeRailsPay.identifier,
    ).order_by("-pk")
    for refund in qs[:200]:
        info = refund.info_data or {}
        if refund_id and info.get("noderails_refund_id") == refund_id:
            return refund
        if intent_id and info.get("payment_intent_id") == intent_id:
            return refund
    return None


def _handle_paid(event: Event, payload: dict) -> HttpResponse:
    session_id = _extract_session_id(payload)
    intent_id = _extract_intent_id(payload)

    payment = _find_payment(event, session_id, intent_id)
    if payment is None:
        logger.info(
            "NodeRails webhook: no matching OrderPayment (event=%s, session=%s, intent=%s)",
            event.slug, session_id, intent_id,
        )
        return JsonResponse({"ok": True, "matched": False})

    info = payment.info_data or {}
    info.update({
        "payment_intent_id": intent_id or info.get("payment_intent_id"),
        "session_id": session_id or info.get("session_id"),
        "payment_intent_status": (
            (payload.get("paymentIntent") or {}).get("status")
            or info.get("payment_intent_status")
        ),
    })
    payment.info_data = info
    payment.save(update_fields=["info"])

    if payment.state in (OrderPayment.PAYMENT_STATE_CONFIRMED, OrderPayment.PAYMENT_STATE_REFUNDED):
        return JsonResponse({"ok": True, "matched": True, "already": True})

    try:
        payment.confirm()
    except Exception as exc:
        logger.exception("NodeRails webhook confirm failed for payment %s: %s", payment.pk, exc)
        return JsonResponse({"ok": False, "error": str(exc)}, status=200)
    return JsonResponse({"ok": True, "matched": True, "confirmed": True})


def _handle_refunded(event: Event, payload: dict) -> HttpResponse:
    refund_id = _extract_refund_id(payload)
    intent_id = _extract_intent_id(payload)
    refund = _find_refund(event, refund_id, intent_id)
    if refund is None:
        logger.info(
            "NodeRails webhook: no matching OrderRefund (event=%s, refund=%s, intent=%s)",
            event.slug, refund_id, intent_id,
        )
        return JsonResponse({"ok": True, "matched": False})

    info = refund.info_data or {}
    info.update({
        "noderails_refund_id": refund_id or info.get("noderails_refund_id"),
        "payment_intent_id": intent_id or info.get("payment_intent_id"),
        "tx_hash": payload.get("txHash") or info.get("tx_hash"),
    })
    refund.info_data = info
    refund.save(update_fields=["info"])

    if refund.state == OrderRefund.REFUND_STATE_DONE:
        return JsonResponse({"ok": True, "matched": True, "already": True})

    try:
        refund.done()
    except Exception as exc:
        logger.exception("NodeRails webhook refund.done failed for refund %s: %s", refund.pk, exc)
        return JsonResponse({"ok": False, "error": str(exc)}, status=200)
    return JsonResponse({"ok": True, "matched": True, "done": True})


@csrf_exempt
@require_POST
def webhook(request: HttpRequest, *args, **kwargs) -> HttpResponse:
    """
    Inbound webhook from NodeRails.

    Pretix passes the resolved Event as `request.event` for event-scoped URLs.
    """
    event: Event = getattr(request, "event", None)
    if event is None:
        return HttpResponseBadRequest("Unknown event")

    provider = _provider(event)
    secret = provider.webhook_secret()
    raw_body = request.body or b""

    try:
        verify_signature(
            secret=secret,
            raw_body=raw_body,
            signature_header=request.META.get(DJANGO_SIGNATURE_HEADER),
            timestamp_header=request.META.get(DJANGO_TIMESTAMP_HEADER),
        )
    except NodeRailsSignatureError as exc:
        logger.warning("NodeRails webhook signature rejected: %s", exc)
        return HttpResponse("invalid signature", status=401)

    try:
        body = json.loads(raw_body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest("invalid json")

    event_name = body.get("event") or ""
    payload = body.get("data") if isinstance(body.get("data"), dict) else body

    if event_name in PAID_EVENTS:
        return _handle_paid(event, payload)
    if event_name in REFUND_EVENTS:
        return _handle_refunded(event, payload)
    if event_name == "test.ping":
        return JsonResponse({"ok": True, "test": True})

    logger.info("NodeRails webhook ignored event %s for %s", event_name, event.slug)
    return JsonResponse({"ok": True, "ignored": True})


@require_POST
def refresh_status(request: HttpRequest, *args, **kwargs) -> HttpResponse:
    """Admin-triggered status reconcile for a single payment."""
    event: Event = getattr(request, "event", None)
    if event is None:
        return HttpResponseBadRequest("Unknown event")
    payment_id = request.POST.get("payment")
    if not payment_id:
        return HttpResponseBadRequest("Missing payment id")

    try:
        payment = OrderPayment.objects.get(pk=payment_id, order__event=event)
    except OrderPayment.DoesNotExist:
        return HttpResponseBadRequest("Unknown payment")

    info = payment.info_data or {}
    session_id = info.get("session_id")
    if not session_id:
        return JsonResponse({"ok": False, "error": "no session id on payment"})

    provider = _provider(event)
    client = NodeRailsClient(
        api_key=provider._conf("api_key", fallback_to_live=True),
        base_url=provider._api_base_url(),
    )
    try:
        session = client.get_checkout_session_public(session_id)
    except NodeRailsApiError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=502)

    intent = (session or {}).get("paymentIntent") or {}
    info.update({
        "session_status": session.get("status"),
        "payment_intent_id": intent.get("id") or info.get("payment_intent_id"),
        "payment_intent_status": intent.get("status"),
    })
    payment.info_data = info
    payment.save(update_fields=["info"])

    if (intent.get("status") or "").upper() in ("AUTHORIZED", "CAPTURED", "SETTLED"):
        if payment.state != OrderPayment.PAYMENT_STATE_CONFIRMED:
            try:
                payment.confirm()
            except Exception as exc:
                return JsonResponse({"ok": False, "error": str(exc)}, status=200)
    return JsonResponse({"ok": True, "session_status": session.get("status")})
