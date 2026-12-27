#!/usr/bin/env bash
# Write .env for this server, with new random secrets. Never overwrites an existing one.
# Usage: ./setup.sh app.example.com
set -euo pipefail
cd "$(dirname "$0")"
address=${1:?Usage: $0 ADDRESS, for example app.example.com}
[[ $address =~ ^[a-z0-9.-]+\.[a-z0-9-]+$ ]] || { echo "Give only the address, without https://" >&2; exit 1; }
[[ ! -e .env ]] || { echo ".env exists already. Edit it instead: new secrets would lock you out of your data." >&2; exit 1; }
random() { openssl rand -hex 32; }
umask 077
cat > .env <<EOF
SITE_ADDRESS=$address

# Made by setup.sh. KEEP A COPY of this file in a password manager: without BACKUP_PASSPHRASE no backup can be
# opened, and without INTEGRATIONS_ENCRYPTION_KEY saved cloud connections can't be read.
SECRET_KEY=$(random)
ADMIN_API_KEY=$(random)
INTEGRATIONS_ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
POSTGRES_PASSWORD=$(random)
REDIS_PASSWORD=$(random)
BACKUP_PASSPHRASE=$(random)

# Who runs Heliox, for the terms and privacy pages. They say "draft" until all three are set. Rebuild after a change
LEGAL_NAME=
LEGAL_EMAIL=
# The country or state whose law applies
LEGAL_LAW=

# Email. Without it nobody can confirm an address or reset a password. For Gmail: smtp.gmail.com, your address, and
# an app password. Values with spaces or < > need the single quotes.
SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
EMAIL_FROM='Heliox <you@example.com>'
SUPPORT_EMAIL=
# Or, instead of the four SMTP lines, a key from resend.com
RESEND_API_KEY=

# Alerts. A check at healthchecks.io (free) emails you when this address isn't called, so also when the server is gone
HEARTBEAT_URL=
ALERT_SLACK_WEBHOOK_URL=

# A copy of each backup away from this server, in any S3-compatible bucket: https://ENDPOINT/BUCKET
BACKUP_S3_URL=
BACKUP_S3_REGION=
BACKUP_S3_KEY=
BACKUP_S3_SECRET=

# Optional: lets someone who forgot their password try again at once instead of after 15 minutes (hcaptcha.com, free)
HCAPTCHA_SITE_KEY=
HCAPTCHA_SECRET_KEY=
EOF
echo "Wrote $(pwd)/.env. Fill in email, alerts and the backup bucket, then keep a copy somewhere safe."
