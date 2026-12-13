"""Which outbound webhook URLs Heliox will store and POST to (HLX-107).

A team admin supplies the Slack webhook URL, and the server POSTs to it. Without a check, that
is a server-side request forgery path: an admin could point it at the cloud metadata service or
an internal address. Policy:

* https to a host in SLACK_WEBHOOK_ALLOWED_HOSTS (default hooks.slack.com), default port only;
* http(s) to loopback only when SLACK_WEBHOOK_ALLOW_LOOPBACK is on *and* ENV=dev, so a local sink can
  stand in for Slack (ENV defaults to dev, so the opt-in keeps a misconfigured server closed);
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


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _normalise_host(host: str) -> str:
    host = host.strip().lower()
    return host[:-1] if host.endswith(".") else host  # one trailing dot (FQDN form) only


def _allowed_hosts() -> set[str]:
    raw = get_settings().SLACK_WEBHOOK_ALLOWED_HOSTS or ""
    # Named hosts only: an IP entry (e.g. an internal address) is ignored rather than trusted
    return {h for h in (_normalise_host(x) for x in raw.split(",")) if h and not _is_ip(h)}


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
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise WebhookUrlRejected("Webhook URL must not contain spaces or control characters.")
    if len(url) > MAX_URL_LENGTH:
        raise WebhookUrlRejected("Webhook URL is too long.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookUrlRejected(f"Webhook URL is not a valid URL. {hint}") from None
    scheme = parts.scheme.lower()
    host = _normalise_host(parts.hostname or "")
    if not host:
        raise WebhookUrlRejected(f"Webhook URL has no host. {hint}")
    if parts.username is not None or parts.password is not None:
        raise WebhookUrlRejected("Webhook URL must not contain a username or password.")

    if scheme == "https" and host in allowed and port in (None, 443):
        return url
    settings = get_settings()
    local_sink = settings.SLACK_WEBHOOK_ALLOW_LOOPBACK and settings.ENV == "dev"
    if local_sink and scheme in ("http", "https") and _is_loopback(host):
        return url
    raise WebhookUrlRejected(f"Webhook URL is not allowed. {hint}")


def optional_webhook_url(url):
    """For update/create schemas: None or "" means "no change" or "clear"; anything else is checked."""
    if url is None or (isinstance(url, str) and not url.strip()):
        return url
    return check_webhook_url(url)
