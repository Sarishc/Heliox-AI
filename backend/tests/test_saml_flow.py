"""HLX-123: SAML sign-in from start to session, with the real SAML library and really signed responses."""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import saml
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app
from app.models.team import Team
from app.models.team_saml_config import TeamSamlConfig
from app.models.user import User
import saml_idp

HOSTS = ["https://app.example.com", "https://app.example.com/", "https://app.example.com:8443", "http://localhost:8000"]
ACS = "/api/v1/auth/saml/acs"


@pytest.fixture
def team(db_session):
    team = Team(name="SAML flow", sso_enabled=True)
    db_session.add(team)
    db_session.flush()
    db_session.add(
        TeamSamlConfig(
            team_id=team.id,
            idp_entity_id=saml_idp.ISSUER,
            idp_sso_url=saml_idp.SSO_URL,
            idp_x509_cert=saml_idp.key_and_cert("idp")[1],
            enabled=True,
            default_role="viewer",
        )
    )
    db_session.commit()
    return team


@pytest.fixture
def browser(db_session, monkeypatch):
    """Makes browsers for the API at an address; each has its own cookies."""

    def make(host: str = HOSTS[0]) -> TestClient:
        monkeypatch.setattr(saml.settings, "API_BASE_URL", host)
        # https, because the transaction cookie is Secure (browsers also accept that on http://localhost)
        return TestClient(app, base_url="https://testserver", follow_redirects=False)

    app.dependency_overrides[get_db] = lambda: db_session
    yield make
    app.dependency_overrides.pop(get_db, None)


def _start(client, team) -> str:
    response = client.post("/api/v1/auth/saml/login", json={"team_id": str(team.id)})
    assert response.status_code == 200, response.text
    return response.json()["auth_url"]


def _finish(client, auth_url, saml_response):
    return client.post(ACS, data={"SAMLResponse": saml_response, "RelayState": saml_idp.relay_state(auth_url)})


def _signed_in(client, response) -> bool:
    return get_settings().AUTH_COOKIE_NAME in response.cookies and client.get("/api/v1/me").json()["team_id"] != ""


def _refused(response) -> str:
    assert response.status_code == 303 and get_settings().AUTH_COOKIE_NAME not in response.cookies
    return parse_qs(urlsplit(response.headers["location"]).query)["message"][0]


@pytest.mark.parametrize("host", HOSTS)
def test_sign_in_works_on_the_address_the_browser_uses(browser, team, host) -> None:
    client = browser(host)
    auth_url = _start(client, team)
    assert auth_url.startswith(saml_idp.SSO_URL)

    response = _finish(client, auth_url, saml_idp.respond(auth_url, "new@customer.com"))

    assert response.status_code == 302, response.headers
    assert _signed_in(client, response)


def test_the_direct_link_starts_sign_in_too(browser, team) -> None:
    client = browser()
    auth_url = client.get("/api/v1/auth/saml/login", params={"team_id": str(team.id)}).headers["location"]
    assert _signed_in(client, _finish(client, auth_url, saml_idp.respond(auth_url, "new@customer.com")))


@pytest.mark.parametrize(
    "answer",
    [
        {"signed_by": "someone else"},
        {"acs": "https://other.example.com/api/v1/auth/saml/acs"},
        {"audience": "https://other.example.com/api/v1/auth/saml/metadata"},
        {"request_id": "_another-request"},
        {"minutes": -10},
        {"unsolicited": True},
        {"sha1": True},
        {"sign": "nothing"},
        {"sign": "envelope"},
    ],
    ids=[
        "wrong key",
        "another address",
        "another service",
        "another request",
        "expired",
        "no request",
        "SHA-1",
        "unsigned",
        "only the envelope signed",
    ],
)
def test_an_answer_meant_for_something_else_is_refused(browser, team, answer) -> None:
    client = browser()
    auth_url = _start(client, team)
    response = _finish(client, auth_url, saml_idp.respond(auth_url, "new@customer.com", **answer))
    assert "validation failed" in _refused(response)


def test_a_forged_assertion_beside_the_signed_one_is_refused(browser, team, db_session) -> None:
    client = browser()
    auth_url = _start(client, team)
    answer = saml_idp.wrap(saml_idp.respond(auth_url, "real@customer.com"), "boss@customer.com")
    assert "validation failed" in _refused(_finish(client, auth_url, answer))
    assert db_session.query(User).count() == 0


def test_a_comment_cannot_shorten_the_email(browser, team, db_session) -> None:
    client = browser()
    auth_url = _start(client, team)
    _finish(client, auth_url, saml_idp.respond(auth_url, "boss@customer.com<!-- -->.evil.com"))
    assert [u.email for u in db_session.query(User)] == ["boss@customer.com.evil.com"]


def test_only_an_email_address_names_an_account(browser, team) -> None:
    client = browser()
    auth_url = _start(client, team)
    assert "email" in _refused(_finish(client, auth_url, saml_idp.respond(auth_url, "a@b@customer.com")))


def test_an_oversized_answer_is_refused_unread(browser, team) -> None:
    client = browser()
    assert _refused(_finish(client, _start(client, team), "A" * 600_000)) == "response_too_large"


def test_nothing_is_accepted_while_redis_is_down(browser, team, monkeypatch) -> None:
    client = browser()
    auth_url = _start(client, team)
    answer = saml_idp.respond(auth_url, "new@customer.com")

    def down():
        raise HTTPException(status_code=503, detail="Cache service unavailable")

    monkeypatch.setattr(saml, "require_redis", down)
    assert _refused(_finish(client, auth_url, answer)) == "temporarily_unavailable"
    assert client.post("/api/v1/auth/saml/login", json={"team_id": str(team.id)}).status_code == 503


def test_an_unreadable_answer_is_refused(browser, team) -> None:
    client = browser()
    for junk in ("not base64 at all", "PGE+", ""):
        assert _refused(_finish(client, _start(client, team), junk))


def test_an_answer_works_once_and_only_in_the_browser_that_started(browser, team) -> None:
    client, other = browser(), browser()
    auth_url = _start(client, team)
    answer = saml_idp.respond(auth_url, "new@customer.com")
    assert "Invalid or expired" in _refused(_finish(other, auth_url, answer))
    assert "Invalid or expired" in _refused(_finish(client, auth_url, answer))  # the failed try used it up

    auth_url = _start(client, team)
    answer = saml_idp.respond(auth_url, "new@customer.com")
    assert _finish(client, auth_url, answer).status_code == 302
    assert "Invalid or expired" in _refused(_finish(client, auth_url, answer))


def test_the_binding_cookie_survives_the_idps_cross_site_post(browser, team) -> None:
    response = browser().post("/api/v1/auth/saml/login", json={"team_id": str(team.id)})
    [cookie] = [c for c in response.headers.get_list("set-cookie") if c.startswith(saml.SAML_TX_COOKIE)]
    for flag in ("Secure", "HttpOnly", "SameSite=none", "Path=/"):
        assert flag in cookie


def test_metadata_names_the_same_addresses(browser, team) -> None:
    response = browser().get("/api/v1/auth/saml/metadata", params={"team_id": str(team.id)})
    assert response.status_code == 200
    assert f'Location="https://app.example.com{ACS}"' in response.text
    assert 'entityID="https://app.example.com/api/v1/auth/saml/metadata"' in response.text


def test_trailing_slash_in_the_api_address_changes_nothing(browser, team) -> None:
    plain, slash = (
        browser(host).get("/api/v1/auth/saml/metadata", params={"team_id": str(team.id)}).text
        for host in ("https://app.example.com", "https://app.example.com/")
    )
    assert "example.com//" not in slash
    for address in ("https://app.example.com/api/v1/auth/saml/metadata", f"https://app.example.com{ACS}"):
        assert f'"{address}"' in plain and f'"{address}"' in slash


def test_unusable_idp_settings_are_explained(browser, team, db_session) -> None:
    db_session.query(TeamSamlConfig).one().idp_sso_url = "not a url"
    db_session.commit()
    response = browser().post("/api/v1/auth/saml/login", json={"team_id": str(team.id)})
    assert response.status_code == 400 and "not valid" in response.text
