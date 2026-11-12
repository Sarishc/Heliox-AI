"""
rediss:// connections verify the server certificate and hostname, with no
unverified mode and no fallback; redis:// stays plain for local development.

The handshake tests run a tiny TLS server on 127.0.0.1 that answers enough of
the Redis protocol for PING, with certificates from a throwaway CA made here.
No real Redis or network service is touched.
"""

import datetime
import ipaddress
import socket
import ssl
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

from app.core import cache
from app.core.cache import RedisTLSConfigError, redis_connection_options, redis_tls_options

APP_DIR = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def _isolated_client(monkeypatch):
    monkeypatch.setattr(cache, "_redis_client", None)
    monkeypatch.setattr(cache.settings, "REDIS_SSL_CA_CERTS", "")


# ── Options ─────────────────────────────────────────────────────────────────


def test_rediss_requires_certificate_and_hostname_verification():
    options = redis_connection_options("rediss://cache.example.com:6380/0", timeout=2)
    assert options["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert options["ssl_check_hostname"] is True
    assert "ssl_ca_certs" not in options  # the system trust store
    assert options["decode_responses"] is True and options["socket_timeout"] == 2


def test_redis_keeps_plain_local_behaviour():
    options = redis_connection_options("redis://localhost:6379/0", timeout=2)
    assert options == {"decode_responses": True, "socket_connect_timeout": 2, "socket_timeout": 2}
    assert redis_tls_options("redis://:password@redis:6379/0") is None


def test_custom_ca_bundle_is_used(monkeypatch, tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setattr(cache.settings, "REDIS_SSL_CA_CERTS", f"  {bundle}  ")
    options = redis_tls_options("rediss://cache.example.com:6380")
    assert options["ssl_ca_certs"] == str(bundle)
    assert options["ssl_cert_reqs"] == ssl.CERT_REQUIRED and options["ssl_check_hostname"] is True


@pytest.mark.parametrize(
    "url",
    [
        "rediss://cache.example.com:6380/0?ssl_cert_reqs=none",
        "rediss://cache.example.com:6380/0?ssl_cert_reqs=CERT_NONE",
        "rediss://cache.example.com:6380/0?ssl_check_hostname=false",
        "rediss://cache.example.com:6380/0?SSL_CERT_REQS=optional",
        "rediss://cache.example.com:6380/0?db=0&ssl_ca_certs=/tmp/attacker.pem",
        "redis://localhost:6379/0?ssl_cert_reqs=none",
    ],
)
def test_url_cannot_override_tls_settings(url):
    """redis-py lets URL options override code: any ssl_* option in REDIS_URL is refused."""
    with pytest.raises(RedisTLSConfigError):
        redis_tls_options(url)


def test_unreadable_ca_bundle_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(cache.settings, "REDIS_SSL_CA_CERTS", str(tmp_path / "missing.pem"))
    with pytest.raises(RedisTLSConfigError):
        redis_tls_options("rediss://cache.example.com:6380")


def test_ca_bundle_without_tls_is_refused(monkeypatch, tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text("x")
    monkeypatch.setattr(cache.settings, "REDIS_SSL_CA_CERTS", str(bundle))
    with pytest.raises(RedisTLSConfigError):
        redis_tls_options("redis://localhost:6379/0")


def test_error_messages_hold_no_secrets(monkeypatch):
    with pytest.raises(RedisTLSConfigError) as refused:
        redis_tls_options("rediss://:hunter2-password@cache.example.com:6380/0?ssl_cert_reqs=none")
    assert "hunter2" not in str(refused.value) and "cache.example.com" not in str(refused.value)


# ── Clients built from the options ──────────────────────────────────────────


def test_redis_py_connections_verify(monkeypatch):
    """The options reach redis-py's SSL connection unchanged (nothing is connected)."""
    import redis

    url = "rediss://cache.example.com:6380/0"
    connection = redis.from_url(url, **redis_connection_options(url, timeout=2)).connection_pool.make_connection()
    assert isinstance(connection, redis.SSLConnection)
    assert connection.cert_reqs == ssl.CERT_REQUIRED
    assert connection.check_hostname is True


def test_unsafe_tls_config_fails_closed(monkeypatch):
    calls = []
    monkeypatch.setattr(cache.settings, "REDIS_URL", "rediss://cache.example.com:6380/0?ssl_cert_reqs=none")
    monkeypatch.setattr(cache.redis, "from_url", lambda *a, **k: calls.append(k))
    assert cache.get_redis() is None
    assert calls == [], "no connection is attempted with an unsafe configuration"
    with pytest.raises(HTTPException) as unavailable:
        cache.require_redis()
    assert unavailable.value.status_code == 503


def test_sse_subscriber_uses_the_verified_options():
    source = (APP_DIR / "api" / "routes" / "events.py").read_text()
    assert "redis_connection_options(settings.REDIS_URL" in source


def test_celery_broker_and_backend_verify(monkeypatch):
    import importlib

    import app.celery_app as celery_module
    from app.core import config

    # The module reads get_settings() on import; give it a rediss:// URL whatever the cache holds
    tls_settings = config.get_settings().model_copy(update={"REDIS_URL": "rediss://cache.example.com:6380/0"})
    monkeypatch.setattr(config, "get_settings", lambda: tls_settings)
    try:
        reloaded = importlib.reload(celery_module)
        for key in ("broker_use_ssl", "redis_backend_use_ssl"):
            tls = reloaded.celery_app.conf[key]
            assert tls["ssl_cert_reqs"] == ssl.CERT_REQUIRED and tls["ssl_check_hostname"] is True
    finally:
        monkeypatch.undo()
        importlib.reload(celery_module)


def test_no_unverified_tls_anywhere_in_the_app():
    offenders = [
        f"{path.relative_to(APP_DIR)}"
        for path in APP_DIR.rglob("*.py")
        if any(
            marker in path.read_text()
            for marker in ('"ssl_cert_reqs"] = None', "ssl_cert_reqs=None", "CERT_NONE", "check_hostname=False")
        )
    ]
    assert offenders == []


# ── Real TLS handshakes against a local test server ─────────────────────────


def _key():
    return ec.generate_private_key(ec.SECP256R1())


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _certificates(tmp_path, server_names):
    """A throwaway CA, and a server certificate it signed for `server_names`."""
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key, server_key = _key(), _key()
    ca = (
        x509.CertificateBuilder()
        .subject_name(_name("Heliox test CA"))
        .issuer_name(_name("Heliox test CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    alt_names = [
        x509.IPAddress(ipaddress.ip_address(name)) if name[0].isdigit() else x509.DNSName(name) for name in server_names
    ]
    server = (
        x509.CertificateBuilder()
        .subject_name(_name(server_names[0]))
        .issuer_name(ca.subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_path, cert_path, key_path = tmp_path / "ca.pem", tmp_path / "server.pem", tmp_path / "server.key"
    ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(server.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return ca_path, cert_path, key_path


class _TLSRedisStub:
    """Accepts TLS connections and answers each Redis command: +PONG for PING, +OK otherwise."""

    def __init__(self, cert_path, key_path):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert_path, key_path)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.sock.settimeout(5)
        self.port = self.sock.getsockname()[1]
        self.handshakes = 0
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                raw, _ = self.sock.accept()
            except OSError:
                return
            try:
                with self.context.wrap_socket(raw, server_side=True) as conn:
                    self.handshakes += 1
                    conn.settimeout(2)
                    buffer = b""
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buffer += chunk
                        buffer = self._answer(conn, buffer)
            except (ssl.SSLError, OSError):
                continue

    @staticmethod
    def _answer(conn, buffer):
        while buffer.startswith(b"*"):
            lines = buffer.split(b"\r\n")
            count = int(lines[0][1:])
            if len(lines) < 1 + 2 * count + 1:
                return buffer
            command = lines[2].upper()
            conn.sendall(b"+PONG\r\n" if command == b"PING" else b"+OK\r\n")
            consumed = b"\r\n".join(lines[: 1 + 2 * count]) + b"\r\n"
            buffer = buffer[len(consumed) :]
        return buffer

    def close(self):
        self.sock.close()


@pytest.fixture
def tls_server(tmp_path):
    servers = []

    def _start(server_names):
        ca_path, cert_path, key_path = _certificates(tmp_path, server_names)
        server = _TLSRedisStub(cert_path, key_path)
        servers.append(server)
        return server, ca_path

    yield _start
    for server in servers:
        server.close()


def _connect(monkeypatch, url, ca_path=None):
    monkeypatch.setattr(cache.settings, "REDIS_URL", url)
    monkeypatch.setattr(cache.settings, "REDIS_SSL_CA_CERTS", str(ca_path) if ca_path else "")
    monkeypatch.setattr(cache, "_redis_client", None)
    return cache.get_redis()


def test_trusted_certificate_for_the_right_host_connects(monkeypatch, tls_server):
    server, ca_path = tls_server(["localhost", "127.0.0.1"])
    client = _connect(monkeypatch, f"rediss://127.0.0.1:{server.port}/0", ca_path)
    assert client is not None and client.ping() is True


def test_untrusted_certificate_is_refused_without_fallback(monkeypatch, tls_server):
    """No custom CA: the throwaway CA is not in the system trust store, so nothing connects."""
    server, _ = tls_server(["localhost", "127.0.0.1"])
    assert _connect(monkeypatch, f"rediss://127.0.0.1:{server.port}/0") is None
    with pytest.raises(HTTPException) as unavailable:
        cache.require_redis()
    assert unavailable.value.status_code == 503


def test_certificate_for_another_host_is_refused(monkeypatch, tls_server):
    """Trusted CA, but the certificate names another host: hostname verification refuses it."""
    server, ca_path = tls_server(["other.example.com"])
    assert _connect(monkeypatch, f"rediss://127.0.0.1:{server.port}/0", ca_path) is None
