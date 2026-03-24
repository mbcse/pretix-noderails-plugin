"""
NodeRails payment provider for Pretix.

Lifecycle:
  1. payment_form_render  -> create a NodeRails CheckoutSession, stash id in
                              the user's session.
  2. checkout_confirm_render -> render an iframe to the NodeRails hosted
                              checkout UI plus a JS poller that watches the
                              session status.
  3. execute_payment      -> server-side verify the session; if NodeRails has
                              already authorised the payment, confirm
                              immediately, otherwise leave it pending and let
                              the webhook finalise.
  4. execute_refund       -> POST /payments/intents/:id/refund and let the
                              `payment.refunded` webhook call refund.done().
"""
from __future__ import annotations

import logging
import uuid
from collections import OrderedDict
from decimal import Decimal
from typing import Any, Dict, Optional

from django import forms
from django.http import HttpRequest
from django.template.loader import get_template
from django.utils.translation import gettext_lazy as _

from pretix.base.models import OrderPayment, OrderRefund
from pretix.base.payment import BasePaymentProvider, PaymentException

from .client import DEFAULT_BASE_URL, NodeRailsClient
from .exceptions import NodeRailsApiError, NodeRailsConfigError

logger = logging.getLogger(__name__)


DEFAULT_PAYMENT_UI_URL = "https://pay.noderails.com"

AUTHORIZED_STATES = {"AUTHORIZED", "CAPTURED", "SETTLED"}
PENDING_STATES = {"REQUIRES_PAYMENT_METHOD", "REQUIRES_ACTION", "PROCESSING"}


class NodeRailsPay(BasePaymentProvider):
    identifier = "noderails"
    verbose_name = _("NodeRails (crypto)")
    public_name = _("Pay with crypto")
    abort_pending_allowed = True
    execute_payment_needs_user = True

    # ── Admin settings form ──────────────────────────────────────

    @property
    def settings_form_fields(self):
        fields = [
            (
                "api_base_url",
                forms.URLField(
                    label=_("NodeRails API base URL"),
                    help_text=_("Override only for staging."),
                    initial=DEFAULT_BASE_URL,
                    required=True,
                ),
            ),
            (
                "payment_ui_url",
                forms.URLField(
                    label=_("NodeRails hosted-checkout URL"),
                    help_text=_("Origin embedded in the checkout iframe."),
                    initial=DEFAULT_PAYMENT_UI_URL,
                    required=True,
                ),
            ),
            (
                "app_id",
                forms.CharField(
                    label=_("NodeRails App ID (live)"),
                    help_text=_("UUID of your NodeRails app."),
                    required=True,
                ),
            ),
            (
                "api_key",
                forms.CharField(
                    label=_("NodeRails API Secret Key (live)"),
                    help_text=_(
                        "Secret API key with PAYMENTS_VIEW + REFUNDS_MANAGE "
                        "permissions. Stored encrypted by Pretix."
                    ),
                    widget=forms.PasswordInput(render_value=True),
                    required=True,
                ),
            ),
            (
                "webhook_secret",
                forms.CharField(
                    label=_("Webhook signing secret (live)"),
                    help_text=_(
                        "Secret returned when you create the webhook in the "
                        "NodeRails dashboard. Used to verify inbound events."
                    ),
                    widget=forms.PasswordInput(render_value=True),
                    required=True,
                ),
            ),
            (
                "app_id_test",
                forms.CharField(
                    label=_("NodeRails App ID (test)"),
                    help_text=_("Used when the Pretix event is in test mode."),
                    required=False,
                ),
            ),
            (
                "api_key_test",
                forms.CharField(
                    label=_("NodeRails API Secret Key (test)"),
                    widget=forms.PasswordInput(render_value=True),
                    required=False,
                ),
            ),
            (
                "webhook_secret_test",
                forms.CharField(
                    label=_("Webhook signing secret (test)"),
                    widget=forms.PasswordInput(render_value=True),
                    required=False,
                ),
            ),
            (
                "currency",
                forms.CharField(
                    label=_("Pricing currency sent to NodeRails"),
                    help_text=_("Three-letter ISO currency code."),
                    initial="USD",
                    required=True,
                ),
            ),
        ]
        return OrderedDict(list(super().settings_form_fields.items()) + fields)

    # ── Helpers ──────────────────────────────────────────────────

    def _is_test(self) -> bool:
        return bool(getattr(self.event, "testmode", False))

    def _conf(self, key: str, fallback_to_live: bool = False) -> str:
        """Return the test or live setting depending on event.testmode."""
        if self._is_test():
            value = self.settings.get(f"{key}_test") or ""
            if value or not fallback_to_live:
                return value
        return self.settings.get(key) or ""

    def _api_base_url(self) -> str:
        return (self.settings.get("api_base_url") or DEFAULT_BASE_URL).rstrip("/")

    def _payment_ui_url(self) -> str:
        return (self.settings.get("payment_ui_url") or DEFAULT_PAYMENT_UI_URL).rstrip("/")

    def _client(self) -> NodeRailsClient:
        api_key = self._conf("api_key", fallback_to_live=True)
        if not api_key:
            raise NodeRailsConfigError("NodeRails API key is not configured")
        return NodeRailsClient(api_key=api_key, base_url=self._api_base_url())

    def _app_id(self) -> str:
        app_id = self._conf("app_id", fallback_to_live=True)
        if not app_id:
            raise NodeRailsConfigError("NodeRails App ID is not configured")
        return app_id

    def webhook_secret(self) -> str:
        """Public — used by the webhook view."""
        return self._conf("webhook_secret", fallback_to_live=True)

    # ── Validation ───────────────────────────────────────────────

    def is_allowed(self, request: HttpRequest, total: Optional[Decimal] = None) -> bool:  # type: ignore[override]
        configured = bool(
            self._conf("api_key", fallback_to_live=True)
            and self._conf("app_id", fallback_to_live=True)
            and self._conf("webhook_secret", fallback_to_live=True)
        )
        if not configured:
            logger.warning("NodeRails plugin not configured for event %s", self.event.slug)
            return False
        return super().is_allowed(request, total)

    def order_change_allowed(self, order, request=None) -> bool:  # type: ignore[override]
        return self.is_allowed(request) and super().order_change_allowed(order, request)

    # ── Session creation ─────────────────────────────────────────

    def _session_key(self) -> str:
        return f"payment_noderails_{self.event.id}"

    def _build_metadata(self, request: HttpRequest, payment: Optional[OrderPayment] = None) -> Dict[str, Any]:
        meta: Dict[str, Any] = {
            "pretix_event_id": str(self.event.id),
            "pretix_event_slug": self.event.slug,
            "pretix_organizer": self.event.organizer.slug,
        }
        if payment is not None:
            meta["pretix_order_code"] = payment.order.code
            meta["pretix_payment_id"] = str(payment.pk)
            if payment.order.email:
                meta["attendee_email"] = payment.order.email
        else:
            cart_id = request.session.get(f"current_cart_event_{self.event.id}")
            if cart_id:
                cart = request.session.get("carts", {}).get(cart_id, {})
                if cart.get("email"):
                    meta["attendee_email"] = cart["email"]
        return meta

    def _create_session(
        self,
        request: HttpRequest,
        total: Decimal,
        item_name: str,
        payment: Optional[OrderPayment] = None,
    ) -> Dict[str, Any]:
        """Create a NodeRails checkout session and stash its id in the user session."""
        client = self._client()
        success_url = request.build_absolute_uri("/")
        cancel_url = request.build_absolute_uri("/")
        idem_basis = (
            f"pay-{payment.pk}" if payment is not None
            else f"cart-{request.session.session_key or uuid.uuid4()}-{total}"
        )
        idempotency_key = f"pretix-noderails-{self.event.id}-{idem_basis}"
        currency = self.settings.get("currency") or "USD"

        try:
            data = client.create_checkout_session(
                app_id=self._app_id(),
                success_url=success_url,
                cancel_url=cancel_url,
                items=[{
                    "name": item_name,
                    "amount": f"{Decimal(total):.2f}",
                    "currency": currency,
                    "quantity": 1,
                }],
                metadata=self._build_metadata(request, payment),
                expires_in_minutes=30,
                idempotency_key=idempotency_key,
            )
        except NodeRailsApiError as exc:
            logger.error("NodeRails create_checkout_session failed: %s", exc)
            raise PaymentException(_("Could not create NodeRails checkout session.")) from exc

        session_id = data.get("id")
        if not session_id:
            raise PaymentException(_("NodeRails returned no session id."))

        request.session[self._session_key()] = {
            "session_id": session_id,
            "total": str(total),
            "currency": currency,
        }
        return data

    # ── Checkout step: payment-method form ───────────────────────

    def payment_form_render(self, request: HttpRequest, total: Decimal, order=None) -> str:  # type: ignore[override]
        item_name = _("Tickets for %(event)s") % {"event": str(self.event.name)}
        try:
            self._create_session(request, total, str(item_name))
        except (NodeRailsConfigError, PaymentException) as exc:
            logger.warning("NodeRails session creation failed in payment_form_render: %s", exc)
            return get_template("pretix_noderails/checkout_payment_error.html").render(
                {"error": str(exc)}
            )
        return get_template("pretix_noderails/checkout_payment_form.html").render({})

    def payment_is_valid_session(self, request: HttpRequest) -> bool:  # type: ignore[override]
        info = request.session.get(self._session_key())
        return bool(info and info.get("session_id"))

    # ── Checkout step: confirmation screen with iframe ───────────

    def checkout_confirm_render(self, request, order=None, info_data=None) -> str:  # type: ignore[override]
        info = request.session.get(self._session_key()) or {}
        session_id = info.get("session_id")
        if not session_id:
            return get_template("pretix_noderails/checkout_payment_error.html").render(
                {"error": _("No NodeRails checkout session — please pick the payment method again.")}
            )
        ctx = self._iframe_context(session_id)
        return get_template("pretix_noderails/checkout_payment_confirm.html").render(ctx)

    def payment_pending_render(self, request: HttpRequest, payment: OrderPayment) -> str:  # type: ignore[override]
        info = (payment.info_data or {})
        session_id = info.get("session_id")
        if not session_id:
            return get_template("pretix_noderails/pending.html").render({"payment": payment})
        ctx = self._iframe_context(session_id)
        ctx["payment"] = payment
        return get_template("pretix_noderails/pending.html").render(ctx)

    def payment_prepare(self, request: HttpRequest, payment: OrderPayment):  # type: ignore[override]
        """Customer is retrying payment for an existing unpaid order."""
        try:
            self._create_session(
                request,
                Decimal(payment.amount),
                str(_("Tickets for %(event)s") % {"event": str(self.event.name)}),
                payment=payment,
            )
        except (NodeRailsConfigError, PaymentException) as exc:
            logger.warning("NodeRails payment_prepare failed: %s", exc)
            return False
        return True

    def _iframe_context(self, session_id: str) -> Dict[str, Any]:
        return {
            "session_id": session_id,
            "iframe_src": f"{self._payment_ui_url()}/checkout/{session_id}",
            "status_url": f"{self._api_base_url()}/checkout-sessions/public/{session_id}",
            "expected_origin": self._payment_ui_url(),
        }

    # ── Place-order: execute_payment ─────────────────────────────

    def execute_payment(self, request: HttpRequest, payment: OrderPayment):  # type: ignore[override]
        info = request.session.pop(self._session_key(), None) or {}
        session_id = info.get("session_id")
        if not session_id:
            raise PaymentException(_("Missing NodeRails session — please retry payment."))

        existing = payment.info_data or {}
        existing.update({"session_id": session_id})
        payment.info_data = existing
        payment.save(update_fields=["info"])

        try:
            session = self._client().get_checkout_session_public(session_id)
        except NodeRailsApiError as exc:
            logger.warning("NodeRails session lookup failed at execute_payment: %s", exc)
            return None  # leave pending; webhook will finalise

        intent = (session or {}).get("paymentIntent") or {}
        intent_status = (intent.get("status") or "").upper()
        intent_id = intent.get("id")

        merged: Dict[str, Any] = {
            "session_id": session_id,
            "session_status": session.get("status"),
            "payment_intent_id": intent_id,
            "payment_intent_status": intent_status,
        }
        merged_full = {**(payment.info_data or {}), **merged}
        payment.info_data = merged_full
        payment.save(update_fields=["info"])

        if intent_status in AUTHORIZED_STATES:
            try:
                payment.confirm()
            except Exception as exc:
                logger.exception("Failed to confirm payment %s: %s", payment.pk, exc)
                raise PaymentException(str(exc)) from exc
            return None

        # Otherwise: pending. The webhook handler will confirm asynchronously.
        return None

    # ── Refunds ──────────────────────────────────────────────────

    def payment_refund_supported(self, payment: OrderPayment) -> bool:  # type: ignore[override]
        return bool((payment.info_data or {}).get("payment_intent_id"))

    def payment_partial_refund_supported(self, payment: OrderPayment) -> bool:  # type: ignore[override]
        # NodeRails refund API today does not support partial amounts.
        return False

    def execute_refund(self, refund: OrderRefund):  # type: ignore[override]
        info = refund.payment.info_data or {}
        intent_id = info.get("payment_intent_id")
        if not intent_id:
            raise PaymentException(_("This payment has no NodeRails payment intent id."))

        reason = refund.comment or f"Pretix refund for order {refund.order.code}"
        idempotency_key = f"pretix-noderails-refund-{refund.pk}"

        try:
            data = self._client().refund_payment_intent(
                intent_id, reason, idempotency_key=idempotency_key,
            )
        except NodeRailsApiError as exc:
            logger.error("NodeRails refund failed: %s", exc)
            raise PaymentException(_("NodeRails refund could not be initiated.")) from exc

        refund_id = data.get("id") or data.get("refundId")
        existing = refund.info_data or {}
        existing.update({
            "noderails_refund_id": refund_id,
            "payment_intent_id": intent_id,
            "submitted_reason": reason,
        })
        refund.info_data = existing
        refund.save(update_fields=["info"])
        # Do NOT call refund.done() — wait for the payment.refunded webhook.

    # ── Admin views ──────────────────────────────────────────────

    def payment_control_render(self, request: HttpRequest, payment: OrderPayment) -> str:  # type: ignore[override]
        return get_template("pretix_noderails/control.html").render({
            "payment": payment,
            "info": payment.info_data or {},
            "payment_ui_url": self._payment_ui_url(),
        })

    def refund_control_render(self, request: HttpRequest, refund: OrderRefund) -> str:  # type: ignore[override]
        return get_template("pretix_noderails/refund_control.html").render({
            "refund": refund,
            "info": refund.info_data or {},
        })

    def matching_id(self, payment: OrderPayment) -> Optional[str]:  # type: ignore[override]
        return (payment.info_data or {}).get("payment_intent_id") or (payment.info_data or {}).get("session_id")

    def refund_matching_id(self, refund: OrderRefund) -> Optional[str]:  # type: ignore[override]
        return (refund.info_data or {}).get("noderails_refund_id")

    def api_payment_details(self, payment: OrderPayment):  # type: ignore[override]
        info = payment.info_data or {}
        return {
            "session_id": info.get("session_id"),
            "payment_intent_id": info.get("payment_intent_id"),
            "payment_intent_status": info.get("payment_intent_status"),
            "tx_hash": info.get("tx_hash"),
            "chain_id": info.get("chain_id"),
        }

    def api_refund_details(self, refund: OrderRefund):  # type: ignore[override]
        info = refund.info_data or {}
        return {
            "noderails_refund_id": info.get("noderails_refund_id"),
            "payment_intent_id": info.get("payment_intent_id"),
            "tx_hash": info.get("tx_hash"),
        }

    def shred_payment_info(self, obj):  # type: ignore[override]
        info = obj.info_data or {}
        for key in ("attendee_email", "tx_hash", "wallet_address"):
            info.pop(key, None)
        obj.info_data = info
        obj.save(update_fields=["info"])
