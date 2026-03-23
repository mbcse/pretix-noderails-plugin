from django.urls import re_path

from . import views


# Pretix auto-discovers `event_patterns` and prefixes them with
# /<organizer>/<event>/ — so the public webhook URL becomes
#   /<organizer>/<event>/noderails/webhook/
event_patterns = [
    re_path(r"^noderails/webhook/?$", views.webhook, name="webhook"),
    re_path(r"^noderails/refresh/?$", views.refresh_status, name="refresh"),
]
