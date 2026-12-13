# Heliox quickstart

From nothing to your own GPU spend on the dashboard: start Heliox, create an account and an API key,
send data with `curl` or the agent, and see it arrive.

**Every `bash` block on this page runs in CI** (`scripts/doc_test_quickstart.py`, the *Quickstart
Doc Test* job) against a freshly migrated API, and each *Expected output* is checked. If a command
here stops working, CI fails. The only blocks CI skips are the ones that start services; they are
marked, and CI starts the same API itself.

You need Docker with Docker Compose, `curl`, Python 3.10 or newer, and (for the dashboard) Node 22
with pnpm.

## 1. Start Heliox

<!-- doc-test: skip (starts services; CI starts the same API from the same code) -->
```bash
docker compose up -d --build
docker compose exec api alembic upgrade head
```

The API is now on `http://localhost:8000` (interactive docs at `http://localhost:8000/docs`).

## 2. Create your account and sign in

Signing in sets a session cookie, which `curl` keeps in `heliox-cookies.txt`. Requests that change
something with that cookie also need the CSRF token the API sets beside it.

```bash
curl -sf -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"founder@example.com","password":"change-me-1234","full_name":"Founder"}' > /dev/null

curl -sf -c heliox-cookies.txt -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=founder@example.com&password=change-me-1234"
CSRF=$(awk '$6 == "heliox_csrf" {print $7}' heliox-cookies.txt)
```

Expected output:

```text
"message":"Login successful"
```

## 3. Create your team and API key

```bash
API_KEY=$(curl -sf -b heliox-cookies.txt -X POST http://localhost:8000/api/v1/onboarding/welcome \
  -H "X-CSRF-Token: $CSRF" \
  -H "Content-Type: application/json" \
  -d '{"team_name":"Acme AI","api_key_name":"Quickstart key"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["api_key"])')
echo "Got an API key (${#API_KEY} characters)"
```

Expected output:

```text
Got an API key (43 characters)
```

The full key is shown only once: keep it somewhere safe. Everything below uses it, in the
`X-API-Key` header.

## 4. Send data

### With curl

Daily cost per provider and GPU type:

```bash
curl -sf -X POST http://localhost:8000/api/v1/ingest/cost \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"records":[
        {"date":"2026-01-01","provider":"aws","gpu_type":"a100","cost_usd":1000},
        {"date":"2026-01-02","provider":"aws","gpu_type":"a100","cost_usd":1200}
      ]}'
```

Expected output:

```text
"status":"success"
```

GPU-hours used (this is what idle waste and utilization are measured from):

```bash
curl -sf -X POST http://localhost:8000/api/v1/ingest/usage \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"metrics":[
        {"timestamp":"2026-01-01T00:00:00Z","provider":"aws","gpu_type":"a100","gpu_hours":1.5},
        {"timestamp":"2026-01-01T01:00:00Z","provider":"aws","gpu_type":"a100","gpu_hours":1.2}
      ]}'
```

Expected output:

```text
"status":"success"
```

### With the agent

On a GPU machine the agent reads NVIDIA's management library and reports every interval. `--mock`
reports a pretend GPU, so you can try it anywhere. It runs until you stop it with Ctrl-C (CI stops
it after 40 seconds).

<!-- doc-test: run for 40s -->
```bash
python3 -m venv heliox-agent-venv
heliox-agent-venv/bin/pip install -q -r agent/requirements.txt
HELIOX_API_KEY=$API_KEY heliox-agent-venv/bin/python agent/heliox_agent.py \
  --endpoint http://localhost:8000 --interval 10 --sample-seconds 2 --mock
```

Expected output, every 10 seconds:

```text
[heliox-agent] Sent usage
```

On a real GPU host, drop `--mock`, use the default interval (60 s), and run it as a service. See
`agent/README.md` for the DaemonSet and systemd setups.

Uploading a CSV of costs from the dashboard is not self-serve yet; use `/api/v1/ingest/cost` as above.

## 5. Check it arrived

```bash
curl -sf "http://localhost:8000/api/v1/analytics/spend?start=2026-01-01&end=2026-01-02" \
  -H "X-API-Key: $API_KEY"
```

Expected output:

```text
"value":2200.0
```

## 6. Open the dashboard

<!-- doc-test: skip (starts the web app; this test covers the API steps only) -->
```bash
pnpm install
API_PROXY_TARGET=http://localhost:8000 pnpm --filter app dev
```

Open `http://localhost:3000`, sign in as `founder@example.com`, and the Overview shows the $2,200
you just sent.

## Next

- Connect AWS, GCP or Azure billing under **Settings → Integrations**.
- Set a monthly budget under **Budgets & Alerts**, and a Slack webhook or email for alerts.
- API reference: `http://localhost:8000/docs`.
