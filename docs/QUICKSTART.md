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

Run everything on this page from the root of your clone. First give the API its settings file,
with a random secret key (an existing `backend/.env` is left alone):

```bash
[ -f backend/.env ] || cp backend/.env.example backend/.env
if grep -q '^SECRET_KEY=$' backend/.env; then
  sed -i.bak "s/^SECRET_KEY=$/SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')/" backend/.env
  rm backend/.env.bak
fi
grep -q '^SECRET_KEY=.\{32,\}' backend/.env && echo "backend/.env is ready"
```

Expected output:

```text
backend/.env is ready
```

Then start the database, Redis and the API, and create the tables:

<!-- doc-test: skip (starts services; CI starts the same API from the same code) -->
```bash
docker compose up -d --build
docker compose exec api alembic upgrade head
```

The API is now on `http://localhost:8000` (API reference at `http://localhost:8000/docs`).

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

The full key is shown only once: keep it somewhere safe. The steps below send data with it, in the
`X-API-Key` header. On the free plan a key can only send data, so the steps that read data use your
sign-in cookie instead.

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

Jobs, so spend can be split by model and project. Sending a job again updates it:

```bash
curl -sf -X POST http://localhost:8000/api/v1/ingest/jobs \
  -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"jobs":[
        {"job_id":"run-1","model_name":"llama-70b","project":"search","provider":"aws","gpu_type":"a100",
         "gpu_count":4,"status":"completed","start_time":"2026-01-01T01:00:00Z","end_time":"2026-01-01T09:00:00Z"}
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

```bash
python3 -m venv heliox-agent-venv
heliox-agent-venv/bin/pip install -q -r agent/requirements.txt
```

<!-- doc-test: run for 40s -->
```bash
HELIOX_API_KEY=$API_KEY heliox-agent-venv/bin/python agent/heliox_agent.py \
  --endpoint http://localhost:8000 --interval 10 --sample-seconds 2 --mock
```

Expected output, every 10 seconds:

```text
[heliox-agent] Sent usage
```

Its readings are in Heliox under the GPU type `mock-gpu`:

```bash
curl -sf "http://localhost:8000/api/v1/usage/?start_date=$(date -u +%F)" -b heliox-cookies.txt
```

Expected output:

```text
"gpu_type":"mock-gpu"
```

On a real GPU host, drop `--mock`, use the default interval (60 s), and run it as a service. See
`agent/README.md` for the DaemonSet and systemd setups.

Team admins can also upload a CSV of costs in **Settings → Integrations**.

## 5. Check it arrived

```bash
curl -sf "http://localhost:8000/api/v1/analytics/spend?start=2026-01-01&end=2026-01-02" \
  -b heliox-cookies.txt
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
- `heliox-cookies.txt` holds your signed-in session: delete it when you are done
  (`rm heliox-cookies.txt`). It and `heliox-agent-venv/` are git-ignored.
