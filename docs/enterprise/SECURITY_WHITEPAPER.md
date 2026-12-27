# Heliox security overview

What the product does today, for security reviews. Each control names the code or test behind it. Controls that depend on
how Heliox is hosted are listed apart, because the code alone can't guarantee them.

## Sign-in and sessions

| Control | How it works | Where |
|---|---|---|
| Passwords | Stored as bcrypt hashes | `app/auth/security.py` |
| Single sign-on | Google and SAML 2.0, set up per team. Google sign-in needs a verified email | `app/auth/oauth_google.py`, `app/auth/saml.py` |
| Session cookie | `httpOnly`, `SameSite=Lax`, and `Secure` in production and staging | `app/auth/sessions.py` |
| Session length | Ends after 1 hour without activity, and 12 hours after sign-in at the latest | `app/auth/sessions.py` |
| Ending a session | Signing out ends it on the server. A password change or disabled account ends all of that person's sessions | `app/auth/sessions.py` |
| Sign-in through a team's SAML provider | The session reaches that team only | `tests/test_session_one_team.py` |
| Password guessing | 5 attempts a minute per account and client. 5 failures lock the account for 15 minutes | `app/auth/brute_force.py` |

## Access and tenant isolation

- Every team's data is separate. A test calls the API's endpoints with another team's ids and fails if any data comes back
  (`tests/test_wrong_tenant_sweep.py`). Another team's data answers 403 or 404.
- Roles are owner, admin and viewer. A test checks that viewers can't make changes (`tests/test_rbac_viewer_matrix.py`).
- Isolation is enforced in the application. Teams share one database, and PostgreSQL row-level security isn't used.

## API keys

- Shown once and stored as SHA-256 hashes.
- They belong to the team and can expire, be rotated and be revoked. Settings shows when each was last used and flags keys
  made by people who have left. See [API_KEYS.md](../API_KEYS.md).

## Data protection

- Cloud credentials and sign-in tokens are encrypted before they are stored (Fernet: AES-128-CBC with HMAC-SHA256). Production
  refuses to start without its own encryption key.
- Owners can export all of their team's data and delete the team. Deleted data is erased after 30 days. See
  [DATA_RETENTION.md](../DATA_RETENTION.md).
- Error reports sent to Sentry have credentials and sign-in codes removed (`app/core/observability.py`).

## Application controls

- **Rate limit:** 600 requests a minute per person or API key.
- **SQL injection:** queries go through SQLAlchemy with bound parameters.
- **Response headers:** `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and HSTS in
  production and staging.
- **Activity log:** changes to members, invites, API keys, linked accounts, budgets and the team itself are recorded.
- **Every change** to the code runs a dependency scan, a container and secret scan, and the tests above before it can merge.

## Depends on how Heliox is hosted

Confirm these for the environment you are asked about before you state them to a customer.

| Control | What has to be true |
|---|---|
| CSRF token check | `CSRF_PROTECTION_ENABLED=true`. It is **off** by default; the session cookie is `SameSite=Lax` either way |
| HTTPS only | `ENV=production`, behind a proxy that ends TLS |
| Encryption at rest, private network | The Terraform in this repository sets them for AWS (RDS, ElastiCache). Other hosts need their own answer |
| Backups and restore | See [BACKUP_RESTORE_GUIDE.md](BACKUP_RESTORE_GUIDE.md) |

## Not available today

- Two-factor sign-in in Heliox itself. Use SSO and require it at your identity provider.
- A SOC 2 report or a third-party penetration test.

## Incidents

See [INCIDENT_RESPONSE_PLAN.md](INCIDENT_RESPONSE_PLAN.md).
