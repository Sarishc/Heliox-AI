"""Which outbound webhook URLs Heliox will store and POST to (HLX-107).

A team admin supplies the Slack webhook URL, and the server POSTs to it. Without a check, that
is a server-side request forgery path: an admin could point it at the cloud metadata service or
an internal address. Policy:

* https to a host in SLACK_WEBHOOK_ALLOWED_HOSTS (default hooks.slack.com), default port only;
* in local development (ENV=dev) also http(s) to loopback, so a local sink can stand in for Slack;
* nothing else: no credentials in the URL, no other hosts, no raw internal IPs.

No DNS lookup is needed: allowed hosts are named explicitly, so DNS rebinding cannot widen them.
The same check runs when the URL is saved and again before every send.
"""

import ipaddress
from urllib.parse import urlsplit

from app.core.config import get_settings

MAX_URL_LENGTH = 2048


class WebhookUrlRejected(ValueError):
    """The URL is not one Heliox will send to. The message is safe to show to the user."""


def _allowed_hosts() -> set[str]:
    raw = get_settings().SLACK_WEBHOOK_ALLOWED_HOSTS or ""
    return {h.strip().lower().rstrip(".") for h in raw.split(",") if h.strip()}


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_webhook_url(url: str) -> str:
    """Return the URL (stripped) if Heliox may send to it, else raise WebhookUrlRejected."""
    allowed = _allowed_hosts()
    hint = f"Use an https:// webhook on {', '.join(sorted(allowed)) or 'an allowed host'}."
    if not isinstance(url, str) or not url.strip():
        raise WebhookUrlRejected(f"Webhook URL is empty. {hint}")
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise WebhookUrlRejected("Webhook URL is too long.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookUrlRejected(f"Webhook URL is not a valid URL. {hint}") from None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise WebhookUrlRejected(f"Webhook URL has no host. {hint}")
    if parts.username is not None or parts.password is not None:
        raise WebhookUrlRejected("Webhook URL must not contain a username or password.")

    if scheme == "https" and host in allowed and port in (None, 443):
        return url
    if get_settings().ENV == "dev" and scheme in ("http", "https") and _is_loopback(host):
        return url
    raise WebhookUrlRejected(f"Webhook URL is not allowed. {hint}")


def optional_webhook_url(url):
    """For update/create schemas: None or "" means "no change" or "clear"; anything else is checked."""
    if url is None or (isinstance(url, str) and not url.strip()):
        return url
    return check_webhook_url(url)
