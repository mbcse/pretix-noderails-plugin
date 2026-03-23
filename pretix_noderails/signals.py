"""
Pretix signal hooks.

We do two things here:
  1. Register the NodeRails payment provider via `register_payment_providers`.
  2. Merge a small Content-Security-Policy delta into customer-facing
     responses so that the embedded NodeRails iframe and the JS status
     poller can run.
"""
from __future__ import annotations

import logging
from urllib.parse import urlparse

from django.dispatch import receiver

from pretix.base.middleware import _merge_csp, _parse_csp, _render_csp
from pretix.base.signals import register_payment_providers
from pretix.presale.signals import process_response

from .client import DEFAULT_BASE_URL
from .payment import DEFAULT_PAYMENT_UI_URL

logger = logging.getLogger(__name__)


def _origin(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


@receiver(register_payment_providers, dispatch_uid="payment_noderails")
def register_payment_provider(sender, **kwargs):
    from .payment import NodeRailsPay

    return NodeRailsPay


@receiver(process_response, dispatch_uid="noderails_csp")
def add_csp_for_noderails(sender, request, response, **kwargs):
    """Merge NodeRails origins into the page CSP so the iframe + poller work."""
    event = getattr(request, "event", None) or sender
    if event is None:
        return response

    try:
        from .payment import NodeRailsPay

        provider = NodeRailsPay(event)
        api_origin = _origin(provider._api_base_url()) or _origin(DEFAULT_BASE_URL)
        ui_origin = _origin(provider._payment_ui_url()) or _origin(DEFAULT_PAYMENT_UI_URL)
    except Exception as exc:
        logger.debug("Skipping NodeRails CSP merge: %s", exc)
        return response

    csp = {}
    if "Content-Security-Policy" in response:
        csp = _parse_csp(response["Content-Security-Policy"])

    delta = {
        "frame-src": [ui_origin] if ui_origin else [],
        "img-src": [ui_origin] if ui_origin else [],
        "connect-src": [api_origin, ui_origin],
    }
    delta = {k: [v for v in vals if v] for k, vals in delta.items()}
    delta = {k: v for k, v in delta.items() if v}
    if delta:
        _merge_csp(csp, delta)
        response["Content-Security-Policy"] = _render_csp(csp)
    return response
