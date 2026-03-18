from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _

from . import __version__


class PluginApp(AppConfig):
    name = "pretix_noderails"
    verbose_name = "Pretix NodeRails Payment Provider"

    class PretixPluginMeta:
        name = _("NodeRails Payments")
        author = "NodeRails"
        category = "PAYMENT"
        description = _(
            "Accept crypto payments for Pretix tickets via NodeRails. "
            "Customers pay through an embedded NodeRails hosted checkout, "
            "settlement and refunds are handled on-chain by NodeRails."
        )
        visible = True
        version = __version__
        compatibility = "pretix>=4.16.0"

    def ready(self):
        from . import signals  # noqa: F401


default_app_config = "pretix_noderails.apps.PluginApp"
