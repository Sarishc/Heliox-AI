"""Email over SMTP: always encrypted, readable without HTML, and a refusal is a failure."""

import asyncio
import smtplib
import ssl

import pytest

from app.services import email_notifications as emails


class FakeServer:
    """Records what a mail server would see."""

    sent: list = []
    calls: list = []
    refuse: dict = {}

    def __init__(self, host, port, timeout, context=None):
        self.calls.append(("tls" if context else "plain", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def starttls(self, context):
        assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
        self.calls.append(("starttls",))

    def login(self, username, password):
        self.calls.append(("login", username, password))

    def send_message(self, message, to_addrs):
        self.sent.append((message, to_addrs))
        return self.refuse


@pytest.fixture
def server(monkeypatch):
    FakeServer.sent, FakeServer.calls, FakeServer.refuse = [], [], {}
    monkeypatch.setattr(smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeServer)
    settings = emails.settings  # the object the sender reads
    for name, value in {
        "RESEND_API_KEY": "",
        "SMTP_HOST": "smtp.example.com",
        "SMTP_PORT": 587,
        "SMTP_USERNAME": "heliox@example.com",
        "SMTP_PASSWORD": "app-password",
        "EMAIL_FROM": "Heliox <heliox@example.com>",
    }.items():
        monkeypatch.setattr(settings, name, value)
    return FakeServer


def _send(
    subject="Hello\r\nBcc: thief@example.com", html='<p>Hi &amp; welcome</p><a href="https://x.test/v?t=1">Verify</a>'
):
    return asyncio.run(emails.send_email_alert(to_emails=["a@example.com"], subject=subject, html_body=html))


def test_encrypts_before_it_signs_in(server):
    assert emails.email_delivery_mode() == "smtp" and emails.is_email_configured()
    assert _send() is True
    assert server.calls == [
        ("plain", "smtp.example.com", 587),
        ("starttls",),
        ("login", "heliox@example.com", "app-password"),
    ]


def test_port_465_is_encrypted_from_the_start(server, monkeypatch):
    monkeypatch.setattr(emails.settings, "SMTP_PORT", 465)
    assert _send() is True
    assert [call[0] for call in server.calls] == ["tls", "login"]


def test_has_a_text_version_with_the_link_and_one_subject_line(server):
    _send()
    message, recipients = server.sent[0]
    text = message.get_body(("plain",)).get_content()
    assert "Hi & welcome" in text and "Verify: https://x.test/v?t=1" in text
    assert "Verify" in message.get_body(("html",)).get_content()
    assert "\n" not in message["Subject"] and message["Bcc"] is None and recipients == ["a@example.com"]


def test_a_refused_recipient_or_unreachable_server_is_a_failure(server, monkeypatch, caplog):
    server.refuse = {"a@example.com": (550, b"no such user")}
    assert _send() is False

    def unreachable(*_, **__):
        raise OSError("no route")

    monkeypatch.setattr(smtplib, "SMTP", unreachable)
    assert _send() is False
    assert "a@example.com" not in caplog.text
