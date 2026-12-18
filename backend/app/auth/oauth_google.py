"""Google OAuth authentication implementation."""

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple
from urllib.parse import urlencode
from uuid import UUID

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cache import require_redis
from app.core.config import get_settings
from app.integrations.encryption import get_encryption, is_fernet_token
from app.models.oauth_identity import OAuthIdentity, OAuthProvider
from app.models.user import User
from app.models.team import Team
from app.models.team_member import TeamMember

logger = logging.getLogger(__name__)
settings = get_settings()

# Google OAuth endpoints
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"

# Sign-in transactions live in Redis, shared by every worker and kept across
# restarts. Each one is consumed once (GETDEL) and bound to the browser that
# started it: that browser holds a random binding in an HttpOnly cookie, and
# Redis holds only its SHA-256. A callback opened in any other browser fails,
# which is what stops login CSRF.
STATE_TTL_SECONDS = 600
_STATE_KEY_PREFIX = "google:oauth_state:"
_MAX_STATE_LENGTH = 128
GOOGLE_TX_COOKIE = "heliox_google_tx"
GOOGLE_TX_COOKIE_PATH = "/api/v1/auth/google"
# Over HTTPS the binding cookie is a __Host- cookie. Browsers accept that name only
# with Secure, Path=/ and no Domain, from the exact host, so neither a sibling
# subdomain nor a plain-HTTP response can plant or overwrite one. Without that, a
# planted cookie holding the attacker's binding would defeat the browser check
# (login CSRF). Plain-HTTP local development keeps the unprefixed, path-scoped
# cookie, since browsers won't store a Secure cookie there.
GOOGLE_TX_HOST_COOKIE = "__Host-heliox_google_tx"


def generate_state_nonce() -> Tuple[str, str]:
    """
    Generate secure state and nonce for OAuth flow.

    Returns:
        Tuple of (state, nonce)
    """
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    return state, nonce


def new_browser_binding() -> str:
    """A fresh secret for the transaction cookie of the browser starting sign-in."""
    return secrets.token_urlsafe(32)


def tx_cookie_secure() -> bool:
    """The transaction cookie is Secure everywhere except plain-HTTP local development."""
    return settings.ENV in ("production", "staging") or settings.GOOGLE_REDIRECT_URI.lower().startswith("https://")


def tx_cookie_name() -> str:
    """
    The one name the start route sets and the callback reads. Wherever the cookie is
    Secure it is the __Host- name; the unprefixed name is never read there.
    """
    return GOOGLE_TX_HOST_COOKIE if tx_cookie_secure() else GOOGLE_TX_COOKIE


def tx_cookie_path() -> str:
    """__Host- cookies must have Path=/; the development cookie stays scoped to the Google routes."""
    return "/" if tx_cookie_secure() else GOOGLE_TX_COOKIE_PATH


def _binding_digest(binding: str) -> str:
    return hashlib.sha256(binding.encode("utf-8")).hexdigest()


def store_oauth_state(state: str, team_id: str, nonce: str, binding: str, link_user_id: Optional[str] = None) -> None:
    """
    Record a sign-in transaction in Redis for ten minutes. Fails closed (HTTP 503)
    when Redis is unavailable: no transaction is created anywhere else.
    """
    record = {"team_id": team_id, "nonce": nonce, "binding_sha256": _binding_digest(binding)}
    if link_user_id is not None:
        # This transaction links Google to a signed-in user instead of signing anyone in
        record["link_user_id"] = link_user_id
    require_redis().setex(f"{_STATE_KEY_PREFIX}{state}", STATE_TTL_SECONDS, json.dumps(record))


def validate_and_pop_state(state: str, binding: Optional[str]) -> Optional[dict]:
    """
    Consume a sign-in transaction and check it belongs to this browser.

    The record is removed in the same Redis command that reads it (GETDEL), so a
    state can be used once, even by concurrent callbacks, and a failed binding
    check spends it too. Returns the record, or None if the state is unknown,
    expired, used, or was started by another browser. Fails closed (HTTP 503)
    when Redis is unavailable. Neither the state nor the binding is logged.
    """
    if not state or len(state) > _MAX_STATE_LENGTH:
        logger.warning("Google OAuth callback rejected: malformed state")
        return None

    raw = require_redis().getdel(f"{_STATE_KEY_PREFIX}{state}")
    if not isinstance(raw, (str, bytes)):
        logger.warning("Google OAuth callback rejected: state unknown, expired or already used")
        return None

    try:
        record = json.loads(raw)
        expected = record["binding_sha256"]
    except (TypeError, ValueError, KeyError):
        logger.warning("Google OAuth callback rejected: unreadable state record")
        return None

    if not binding or not isinstance(expected, str) or not secrets.compare_digest(_binding_digest(binding), expected):
        logger.warning("Google OAuth callback rejected: not the browser that started sign-in")
        return None

    return record


def build_google_auth_url(
    team_id: str, redirect_uri: str, *, binding: str, link_user_id: Optional[str] = None
) -> Tuple[str, str]:
    """
    Build Google OAuth authorization URL.

    Args:
        team_id: Team ID for this OAuth flow
        redirect_uri: Backend redirect URI (where Google redirects)
        binding: The secret in the starting browser's transaction cookie
        link_user_id: The signed-in user linking a Google account, or None to sign in

    Returns:
        Tuple of (auth_url, state)
    """
    # Generate state and nonce
    state, nonce = generate_state_nonce()

    # Store state for validation
    store_oauth_state(state, team_id, nonce, binding, link_user_id)

    # Build authorization URL
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "access_type": "offline",  # Get refresh token
        "prompt": "select_account",  # Force account selection
    }

    auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    logger.info(f"Generated Google OAuth URL for team {team_id}")
    return auth_url, state


async def exchange_code_for_token(code: str, redirect_uri: str) -> Dict:
    """
    Exchange authorization code for access token.

    Args:
        code: Authorization code from Google
        redirect_uri: Redirect URI used in auth request

    Returns:
        Token response from Google

    Raises:
        Exception if token exchange fails
    """
    data = {
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient() as client:
        response = await client.post(GOOGLE_TOKEN_URL, data=data)

        if response.status_code != 200:
            error_detail = response.json() if response.text else "Unknown error"
            logger.error(f"Google token exchange failed: {error_detail}")
            raise Exception(f"Failed to exchange code for token: {error_detail}")

        return response.json()


async def get_google_userinfo(access_token: str) -> Dict:
    """
    Get user info from Google.

    Args:
        access_token: Google access token

    Returns:
        User info from Google

    Raises:
        Exception if userinfo request fails
    """
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient() as client:
        response = await client.get(GOOGLE_USERINFO_URL, headers=headers)

        if response.status_code != 200:
            error_detail = response.text
            logger.error(f"Google userinfo request failed: {error_detail}")
            raise Exception(f"Failed to get user info: {error_detail}")

        return response.json()


def check_domain_allowed(email: str, team: Team) -> bool:
    """
    Check if email domain is allowed for team SSO.

    Args:
        email: User email address
        team: Team object

    Returns:
        True if domain is allowed, False otherwise
    """
    if not team.sso_enforce_domain:
        # Domain enforcement disabled
        return True

    if not team.allowed_email_domains:
        # No domains configured, allow all
        return True

    email_domain = email.split("@")[-1].lower()

    # Check if domain is in allowed list
    allowed = any(email_domain == domain.lower() for domain in team.allowed_email_domains)

    if not allowed:
        # Domain and team only: the address itself is personal data.
        logger.warning("SSO email domain %s not allowed for team %s", email_domain, team.id)

    return allowed


def upsert_oauth_identity(
    db: Session,
    team_id: str,
    user: User,
    provider_user_id: str,
    email: str,
    email_verified: bool,
    name: Optional[str],
    picture: Optional[str],
    access_token: Optional[str] = None,
    refresh_token: Optional[str] = None,
    expires_in: Optional[int] = None,
) -> OAuthIdentity:
    """
    Create or update OAuth identity.

    Args:
        db: Database session
        team_id: Team ID
        user: User object
        provider_user_id: Provider's user ID
        email: User email
        email_verified: Whether email is verified
        name: User's full name
        picture: Profile picture URL
        access_token: OAuth access token (optional)
        refresh_token: OAuth refresh token (optional)
        expires_in: Token expiration in seconds (optional)

    Returns:
        OAuthIdentity object
    """
    try:
        team_id = UUID(str(team_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid OAuth team binding") from exc

    # Check if identity already exists
    identity = (
        db.query(OAuthIdentity)
        .filter(
            OAuthIdentity.provider == OAuthProvider.GOOGLE,
            OAuthIdentity.provider_user_id == provider_user_id,
        )
        .first()
    )

    enc = get_encryption()

    if identity:
        # A Google subject stays bound to the user and team it was first bound to
        if identity.user_id != user.id or identity.team_id != team_id:
            raise GoogleSignInRefused(
                "sso_identity_conflict", f"Google identity {identity.id} is bound to another user or team"
            )
        identity.email = email
        identity.email_verified = email_verified
        identity.name = name
        identity.picture = picture
        identity.last_login_at = datetime.now(timezone.utc)

        # Update tokens — always encrypt before storing
        if access_token:
            identity.access_token_encrypted = enc.encrypt_string(access_token)
        if refresh_token:
            identity.refresh_token_encrypted = enc.encrypt_string(refresh_token)
        if expires_in:
            identity.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)

        logger.info(f"Updated OAuth identity for user {user.id}")
    else:
        # Create new identity
        identity = OAuthIdentity(
            team_id=team_id,
            user_id=user.id,
            provider=OAuthProvider.GOOGLE,
            provider_user_id=provider_user_id,
            email=email,
            email_verified=email_verified,
            name=name,
            picture=picture,
            access_token_encrypted=(enc.encrypt_string(access_token) if access_token else None),
            refresh_token_encrypted=(enc.encrypt_string(refresh_token) if refresh_token else None),
            token_expires_at=(datetime.now(timezone.utc) + timedelta(seconds=expires_in) if expires_in else None),
            last_login_at=datetime.now(timezone.utc),
        )
        db.add(identity)
        logger.info(f"Created OAuth identity for user {user.id}")

    db.commit()
    db.refresh(identity)

    return identity


def _decrypt_token_with_fallback(
    raw: str,
    identity_id: str,
    field: str,
) -> Optional[str]:
    """
    Decrypt a stored token with a graceful plaintext fallback.

    Priority:
    1. Decrypt with the current Fernet key → return plaintext.
    2. If decryption fails AND the value looks like a Fernet token (correct
       version byte) → the key has changed; return None so the caller can
       force re-authentication.
    3. If the value does NOT look like a Fernet token → it is a legacy
       plaintext row (pre-migration); return it as-is with a deprecation
       warning so the caller still works during the migration window.
    """
    try:
        enc = get_encryption()
        return enc.decrypt_string(raw)
    except Exception:
        if is_fernet_token(raw):
            logger.warning(
                f"Failed to decrypt {field} for OAuthIdentity {identity_id}. "
                "Value looks encrypted but decryption failed — key may have changed. "
                "User will need to re-authenticate."
            )
            return None
        # Legacy plaintext row — return as-is during migration window
        logger.warning(
            f"OAuthIdentity {identity_id} has a plaintext {field} (pre-migration). "
            "Run migration 029 to encrypt all existing tokens. "
            "Returning raw value for now."
        )
        return raw


def get_decrypted_refresh_token(identity: OAuthIdentity) -> Optional[str]:
    """
    Safely decrypt the refresh token stored on an OAuthIdentity.

    Returns None if the token is absent or if the key has changed (key
    mismatch).  Callers should force re-authentication when None is returned.
    """
    if not identity.refresh_token_encrypted:
        return None
    return _decrypt_token_with_fallback(
        identity.refresh_token_encrypted,
        str(identity.id),
        "refresh_token_encrypted",
    )


def get_decrypted_access_token(identity: OAuthIdentity) -> Optional[str]:
    """Safely decrypt the access token stored on an OAuthIdentity."""
    if not identity.access_token_encrypted:
        return None
    return _decrypt_token_with_fallback(
        identity.access_token_encrypted,
        str(identity.id),
        "access_token_encrypted",
    )


class GoogleSignInRefused(Exception):
    """A Google sign-in that must not proceed; ``code`` goes to /login as ?error=."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def authorize_google_sign_in(
    db: Session, *, team_id: UUID, provider_user_id: str, email_verified: object
) -> Tuple[User, OAuthIdentity]:
    """
    The user and binding a Google sign-in into ``team_id`` may use. Fail closed:

    - Google must report the email as verified, as the boolean True.
    - Only an established binding of this Google subject counts. An email match
      never signs anyone in, and an unknown subject is never enrolled: there is
      no approved invitation or provisioning flow for Google SSO yet.
    - The binding must already belong to this team; it is never moved.
    - The user must be active and still a member of this team. A removed member
      is not re-added, and no membership is ever created here.
    - The user must belong to this team only. Sessions are not limited to one
      team, so a Google session for a multi-team user would reach every team.

    Reads only. Raises GoogleSignInRefused; the caller writes nothing on refusal.
    """
    if email_verified is not True:
        raise GoogleSignInRefused("email_not_verified", f"Google email not verified for {provider_user_id}")

    identities = (
        db.query(OAuthIdentity)
        .filter(OAuthIdentity.provider == OAuthProvider.GOOGLE, OAuthIdentity.provider_user_id == provider_user_id)
        .all()
    )
    if not identities:
        raise GoogleSignInRefused("sso_account_not_linked", f"no Google binding for {provider_user_id}")
    if len(identities) > 1:
        raise GoogleSignInRefused("sso_identity_conflict", f"several Google bindings for {provider_user_id}")
    identity = identities[0]
    if identity.team_id != team_id:
        raise GoogleSignInRefused("sso_team_access_denied", f"Google identity {identity.id} is bound to another team")

    user = db.get(User, identity.user_id)
    if user is None:
        raise GoogleSignInRefused("sso_identity_conflict", f"Google identity {identity.id} has no user")
    if not user.is_active:
        raise GoogleSignInRefused("account_disabled", f"user {user.id} is inactive")

    team_ids = {membership.team_id for membership in db.query(TeamMember).filter(TeamMember.user_id == user.id).all()}
    if team_id not in team_ids:
        raise GoogleSignInRefused("sso_team_access_denied", f"user {user.id} is not a member of team {team_id}")
    if len(team_ids) > 1:
        raise GoogleSignInRefused("sso_multi_team_unsupported", f"user {user.id} belongs to {len(team_ids)} teams")
    return user, identity


def record_google_sign_in(
    identity: OAuthIdentity,
    *,
    email: str,
    name: Optional[str],
    picture: Optional[str],
    access_token: Optional[str],
    refresh_token: Optional[str],
    expires_in: Optional[int],
) -> None:
    """Refresh profile and tokens on an authorized binding. Never changes its user or team; does not commit."""
    enc = get_encryption()
    identity.email = email
    identity.email_verified = True
    identity.name = name
    identity.picture = picture
    identity.last_login_at = datetime.now(timezone.utc)
    if access_token:
        identity.access_token_encrypted = enc.encrypt_string(access_token)
    if refresh_token:
        identity.refresh_token_encrypted = enc.encrypt_string(refresh_token)
    if expires_in:
        identity.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)


def google_link(db: Session, user_id: UUID) -> Optional[OAuthIdentity]:
    """The Google account linked to this user, if any."""
    return (
        db.query(OAuthIdentity)
        .filter(OAuthIdentity.provider == OAuthProvider.GOOGLE, OAuthIdentity.user_id == user_id)
        .first()
    )


def linkable_team(db: Session, user: User) -> Team:
    """
    The team a user may link Google for: their only one, with Google sign-in on.
    Anyone else could not sign in with the link (see authorize_google_sign_in).
    Raises GoogleSignInRefused.
    """
    team_ids = {row.team_id for row in db.query(TeamMember).filter(TeamMember.user_id == user.id).all()}
    if len(team_ids) > 1:
        raise GoogleSignInRefused("sso_multi_team_unsupported", f"user {user.id} belongs to {len(team_ids)} teams")
    team = db.get(Team, team_ids.pop()) if team_ids else None
    if team is None:
        raise GoogleSignInRefused("sso_team_access_denied", f"user {user.id} belongs to no team")
    if not team.sso_enabled:
        raise GoogleSignInRefused("sso_not_enabled", f"Google sign-in is off for team {team.id}")
    return team


def link_google_account(
    db: Session,
    *,
    user_id: UUID,
    team_id: UUID,
    provider_user_id: str,
    email: str,
    email_verified: object,
    name: Optional[str],
    picture: Optional[str],
) -> OAuthIdentity:
    """
    Link a Google account to the user who asked for it while signed in.

    The user comes only from the server-side transaction. The Google email is stored for
    display and is never compared with any Heliox account. A Google account that is already
    linked is never moved, and a user has one link at most. Raises GoogleSignInRefused;
    the caller commits.
    """
    if email_verified is not True:
        raise GoogleSignInRefused("email_not_verified", f"Google email not verified for {provider_user_id}")
    # Locked (PostgreSQL), so two transactions of one user cannot each add a link
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if user is None or not user.is_active:
        raise GoogleSignInRefused("account_disabled", f"user {user_id} is missing or inactive")
    team = linkable_team(db, user)
    if team.id != team_id:
        raise GoogleSignInRefused("sso_team_access_denied", f"user {user_id} changed team while linking")
    if not check_domain_allowed(email, team):
        raise GoogleSignInRefused("domain_not_allowed", f"email domain not allowed for team {team.id}")
    if google_link(db, user.id) is not None:
        raise GoogleSignInRefused("already_linked", f"user {user.id} already has a Google link")
    taken = (
        db.query(OAuthIdentity.id)
        .filter(OAuthIdentity.provider == OAuthProvider.GOOGLE, OAuthIdentity.provider_user_id == provider_user_id)
        .first()
    )
    if taken:
        raise GoogleSignInRefused("sso_identity_conflict", f"Google identity {taken.id} belongs to another user")

    # No tokens are kept: signing in needs none, and the first sign-in refreshes the profile
    identity = OAuthIdentity(
        team_id=team.id,
        user_id=user.id,
        provider=OAuthProvider.GOOGLE,
        provider_user_id=provider_user_id,
        email=email,
        email_verified=True,
        name=name,
        picture=picture,
    )
    db.add(identity)
    try:
        db.flush()
    except IntegrityError as exc:  # linked by someone else at the same moment
        raise GoogleSignInRefused("sso_identity_conflict", "Google identity was linked concurrently") from exc
    return identity
