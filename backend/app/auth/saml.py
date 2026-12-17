"""SAML 2.0 authentication for Okta and other IdPs."""

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import func
from sqlalchemy.orm import Session

_SAML_AVAILABLE: Optional[bool] = None
_SAML_IMPORT_ERROR: Optional[str] = None


def _ensure_saml_imported() -> None:
    global _SAML_AVAILABLE, _SAML_IMPORT_ERROR
    if _SAML_AVAILABLE is not None:
        return
    try:
        from onelogin.saml2.auth import OneLogin_Saml2_Auth  # noqa: F401
        from onelogin.saml2.settings import OneLogin_Saml2_Settings  # noqa: F401

        _SAML_AVAILABLE = True
        _SAML_IMPORT_ERROR = None
    except Exception as e:
        _SAML_AVAILABLE = False
        _SAML_IMPORT_ERROR = str(e)


from app.core.cache import require_redis
from app.core.config import get_settings
from app.core.security import create_access_token
from app.auth.security import ACCESS_TOKEN_EXPIRE_MINUTES
from app.auth.session_scope import ONLY_TEAM_CLAIM
from app.models.team import Team
from app.models.team_saml_config import TeamSamlConfig
from app.models.user import User
from app.models.team_member import TeamMember, TeamRole
from app.models.oauth_identity import OAuthIdentity, OAuthProvider

logger = logging.getLogger(__name__)
settings = get_settings()

# A sign-in in progress lives in Redis, shared by every worker, and is used once. It belongs to the
# browser that started it: that browser holds a random binding in a cookie, Redis holds its SHA-256.
# The IdP posts back from its own site, so the cookie has to be SameSite=None.
STATE_TTL_SECONDS = 600
_STATE_KEY_PREFIX = "saml:login_state:"
SAML_TX_COOKIE = "__Host-heliox_saml_tx"


def _get_saml_classes():
    _check_saml_available()
    from onelogin.saml2.auth import OneLogin_Saml2_Auth
    from onelogin.saml2.settings import OneLogin_Saml2_Settings

    return OneLogin_Saml2_Auth, OneLogin_Saml2_Settings


def _check_saml_available() -> None:
    _ensure_saml_imported()
    if not _SAML_AVAILABLE:
        raise ValueError(f"SAML is not available: {_SAML_IMPORT_ERROR or 'missing dependency'}")


def _api_base() -> str:
    return (settings.API_BASE_URL or "http://localhost:8000").rstrip("/")


def _acs_url() -> str:
    """Where the IdP sends people back: the address the browser uses for the API."""
    return f"{_api_base()}/api/v1/auth/saml/acs"


def _build_saml_settings(
    team_id: str,
    saml_config: TeamSamlConfig,
    slo_url: Optional[str] = None,
):
    """python3-saml settings for a team. Raises ValueError if the saved IdP settings are unusable."""
    sp_entity_id = f"{_api_base()}/api/v1/auth/saml/metadata"

    sp_config = {
        "entityId": sp_entity_id,
        "assertionConsumerService": {
            "url": _acs_url(),
            "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
        },
        "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        "x509cert": "",
        "privateKey": "",
    }
    if slo_url:
        sp_config["singleLogoutService"] = {
            "url": slo_url,
            "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
        }

    _, OneLogin_Saml2_Settings = _get_saml_classes()
    config = {
        "strict": True,
        "debug": settings.ENV == "dev",
        # The assertion itself must be signed, not only the envelope around it, and not with SHA-1
        "security": {"wantAssertionsSigned": True, "rejectDeprecatedAlgorithm": True},
        "sp": sp_config,
        "idp": {
            "entityId": saml_config.idp_entity_id,
            "singleSignOnService": {
                "url": saml_config.idp_sso_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
            "x509cert": saml_config.idp_x509_cert,
        },
    }
    from onelogin.saml2.errors import OneLogin_Saml2_Error

    try:
        return OneLogin_Saml2_Settings(config)
    except OneLogin_Saml2_Error as exc:
        logger.warning(f"Unusable SAML settings for team {team_id}: {exc}")
        raise ValueError("This team's SAML settings are not valid") from exc


def _binding_digest(binding: str) -> str:
    return hashlib.sha256(binding.encode()).hexdigest()


def store_saml_state(state: str, team_id: str, request_id: str, binding: str) -> None:
    """Record a sign-in for ten minutes. HTTP 503 if Redis is down: it is not kept anywhere else."""
    record = {"team_id": team_id, "request_id": request_id, "binding_sha256": _binding_digest(binding)}
    require_redis().setex(f"{_STATE_KEY_PREFIX}{state}", STATE_TTL_SECONDS, json.dumps(record))


def validate_and_pop_saml_state(state: str, binding: Optional[str]) -> Optional[dict]:
    """Consume a sign-in; None if it is unknown, expired, already used or another browser's."""
    if not state or len(state) > 128:
        return None
    raw = require_redis().getdel(f"{_STATE_KEY_PREFIX}{state}")
    if not raw:
        return None
    record = json.loads(raw)
    if not binding or not secrets.compare_digest(_binding_digest(binding), record["binding_sha256"]):
        logger.warning("SAML sign-in refused: not the browser that started it")
        return None
    return record


def init_saml_login(
    db: Session,
    team_id: str,
) -> Tuple[str, str, str]:
    """
    Initiate SAML login. Returns (redirect_url, state, binding); the binding goes in the browser's cookie.
    Raises ValueError if team has no valid SAML config.
    """
    _check_saml_available()
    try:
        parsed_team_id = UUID(str(team_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid team ID") from exc
    team = db.query(Team).filter(Team.id == parsed_team_id).first()
    if not team:
        raise ValueError("Team not found")

    saml_config = (
        db.query(TeamSamlConfig)
        .filter(
            TeamSamlConfig.team_id == parsed_team_id,
            TeamSamlConfig.enabled == True,
        )
        .first()
    )
    if not saml_config:
        raise ValueError("SAML is not configured for this team")

    OneLogin_Saml2_Auth, _ = _get_saml_classes()
    auth = OneLogin_Saml2_Auth(_prepare_request_for_toolkit(), _build_saml_settings(str(team_id), saml_config))
    state, binding = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    redirect_url = auth.login(return_to=state)
    store_saml_state(state, str(team_id), auth.get_last_request_id(), binding)
    return redirect_url, state, binding


def _prepare_request_for_toolkit(post_data: Optional[Dict] = None) -> Dict[str, Any]:
    """
    The request as the IdP addressed it. The library checks a response's destination against this, so
    it comes from the configured address, never from request headers (which a proxy changes).
    """
    acs = urlsplit(_acs_url())
    return {
        "https": "on" if acs.scheme == "https" else "off",
        "http_host": acs.netloc,
        "script_name": "",
        "path_info": acs.path,
        "get_data": {},
        "post_data": post_data or {},
    }


def _answers_request(response_xml: str, request_id: str) -> bool:
    """
    True if the signed assertion names our request. The library accepts an assertion that names none, and
    the envelope's InResponseTo may be unsigned, so either would let an old assertion be used again.
    """
    from onelogin.saml2.constants import OneLogin_Saml2_Constants
    from onelogin.saml2.xml_utils import OneLogin_Saml2_XML

    confirmations = OneLogin_Saml2_XML.to_etree(response_xml).iter(
        f"{{{OneLogin_Saml2_Constants.NS_SAML}}}SubjectConfirmationData"
    )
    named = {c.get("InResponseTo") for c in confirmations}
    return named == {request_id}


def process_saml_response(
    db: Session,
    saml_response: str,
    relay_state: str,
    binding: Optional[str],
) -> Tuple[User, UUID, str]:
    """
    Process SAML response. Returns (user, team_id, session_token).
    Raises ValueError on validation failure.
    """
    _check_saml_available()
    state_data = validate_and_pop_saml_state(relay_state, binding)
    if not state_data:
        raise ValueError("Invalid or expired SAML state")

    team_id = state_data["team_id"]
    team = db.query(Team).filter(Team.id == UUID(team_id)).first()
    if not team:
        raise ValueError("Team not found")

    saml_config = (
        db.query(TeamSamlConfig)
        .filter(
            TeamSamlConfig.team_id == UUID(team_id),
            TeamSamlConfig.enabled == True,
        )
        .first()
    )
    if not saml_config:
        raise ValueError("SAML is not configured for this team")

    OneLogin_Saml2_Auth, _ = _get_saml_classes()
    auth = OneLogin_Saml2_Auth(
        _prepare_request_for_toolkit({"SAMLResponse": saml_response, "RelayState": relay_state}),
        _build_saml_settings(team_id, saml_config),
    )
    try:
        # Only the answer to the request this browser started
        auth.process_response(request_id=state_data["request_id"])
    except Exception as exc:  # the library raises on input it cannot parse
        logger.warning("Unreadable SAML response: %r", exc)
        raise ValueError("SAML validation failed: unreadable response") from exc
    errors = auth.get_errors()
    if errors:
        logger.warning("SAML validation errors: %s (%r)", errors, auth.get_last_error_reason())
        raise ValueError(f"SAML validation failed: {errors[0] if errors else 'Unknown'}")

    if not _answers_request(auth.get_last_response_xml(), state_data["request_id"]):
        raise ValueError("SAML validation failed: not an answer to this sign-in")

    attrs = auth.get_attributes()
    name_id = auth.get_nameid()
    email = (
        attrs.get("email")[0]
        if attrs.get("email")
        else attrs.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress", [None])[0] or name_id
    )
    name = (
        attrs.get("name")[0]
        if attrs.get("name")
        else attrs.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name", [None])[0]
    )
    if not email:
        raise ValueError("SAML assertion missing email")
    try:
        validate_email(email, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("SAML assertion has no valid email address") from exc

    # Domain check if team enforces
    if team.sso_enforce_domain and team.allowed_email_domains:
        domain = email.split("@")[-1].lower()
        if domain not in [d.lower() for d in team.allowed_email_domains]:
            raise ValueError("Email domain not allowed for this team")

    # JIT provision or match existing user
    user = _get_or_create_user_saml(
        db=db,
        team_id=UUID(team_id),
        email=email,
        name=name,
        provider_user_id=name_id or email,
        saml_config=saml_config,
    )

    # Upsert OAuthIdentity for SAML (provider=OKTA)
    _upsert_saml_identity(
        db,
        user.id,
        UUID(team_id),
        provider_user_id=name_id or email,
        email=email,
        name=name,
    )

    session_token = create_access_token(
        data={"sub": user.email, ONLY_TEAM_CLAIM: str(UUID(team_id))},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return user, UUID(team_id), session_token


class SamlSignInRefused(ValueError):
    """A valid assertion that must not sign anyone in. The message is shown on the login page."""


def _saml_subject(team_id: UUID, name_id: str) -> str:
    """The stored id of a SAML subject. A NameID means something only to the IdP that issued it, so it is
    scoped to the team: two teams' IdPs may use the same one, and neither can claim it from the other."""
    return f"{team_id}:{hashlib.sha256(name_id.encode()).hexdigest()}"


def _find_saml_identity(db: Session, team_id: UUID, name_id: str) -> Optional[OAuthIdentity]:
    """This team's link for a subject, including links saved before subjects were scoped."""
    links = (
        db.query(OAuthIdentity)
        .filter(
            OAuthIdentity.provider == OAuthProvider.OKTA,
            OAuthIdentity.team_id == team_id,
            OAuthIdentity.provider_user_id.in_([_saml_subject(team_id, name_id), name_id]),
        )
        .all()
    )
    return next((link for link in links if link.provider_user_id != name_id), links[0] if links else None)


def _get_or_create_user_saml(
    db: Session,
    team_id: UUID,
    email: str,
    name: Optional[str],
    provider_user_id: str,
    saml_config: TeamSamlConfig,
) -> User:
    """The user this team's IdP may sign in, or a newly provisioned one.

    A team's IdP signs people in to that team only. An existing account is accepted when this team is
    the only one it belongs to; people in several teams use their password. An unknown email gets a
    new account with the configured default role.
    """
    identity = _find_saml_identity(db, team_id, provider_user_id)
    if identity:
        user = db.get(User, identity.user_id)
    else:
        matches = db.query(User).filter(func.lower(User.email) == email.lower()).all()
        if len(matches) > 1:
            raise SamlSignInRefused("More than one account uses this email address")
        user = matches[0] if matches else None

    if user:
        if not user.is_active:
            raise SamlSignInRefused("This account is disabled")
        team_ids = {row.team_id for row in db.query(TeamMember).filter(TeamMember.user_id == user.id).all()}
        if team_id not in team_ids:
            raise SamlSignInRefused("This account is not a member of the team. Ask a team admin for an invite")
        if len(team_ids) > 1:
            raise SamlSignInRefused(
                "This account belongs to several teams. Sign in with your password, or use 'Forgot password' to set one"
            )
        if user.is_platform_admin:
            raise SamlSignInRefused(
                "This account can't use team sign-in. Sign in with your password, or use 'Forgot password' to set one"
            )
        return user

    default_role = TeamRole.VIEWER
    try:
        default_role = TeamRole(saml_config.default_role)
    except ValueError:
        pass
    if default_role == TeamRole.OWNER:  # saved before owner stopped being an allowed default
        default_role = TeamRole.ADMIN

    user = User(
        email=email,
        full_name=name,
        hashed_password=secrets.token_urlsafe(32),
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(TeamMember(user_id=user.id, team_id=team_id, role=default_role))
    db.commit()
    db.refresh(user)
    logger.info(f"JIT provisioned user {user.id} for SAML login")
    return user


def _upsert_saml_identity(
    db: Session,
    user_id: UUID,
    team_id: UUID,
    provider_user_id: str,
    email: str,
    name: Optional[str],
) -> OAuthIdentity:
    """Create or update OAuthIdentity for SAML (Okta)."""
    identity = _find_saml_identity(db, team_id, provider_user_id)
    if identity:
        identity.provider_user_id = _saml_subject(team_id, provider_user_id)
        identity.email = email
        identity.name = name
        identity.last_login_at = datetime.utcnow()
    else:
        identity = OAuthIdentity(
            team_id=team_id,
            user_id=user_id,
            provider=OAuthProvider.OKTA,
            provider_user_id=_saml_subject(team_id, provider_user_id),
            email=email,
            email_verified=True,
            name=name,
            last_login_at=datetime.utcnow(),
        )
        db.add(identity)
    db.commit()
    db.refresh(identity)
    return identity


def get_sp_metadata(team_id: str, saml_config: TeamSamlConfig) -> str:
    """Generate SP metadata XML for IdP configuration."""
    metadata = _build_saml_settings(team_id, saml_config).get_sp_metadata()
    return metadata.decode() if isinstance(metadata, bytes) else metadata
