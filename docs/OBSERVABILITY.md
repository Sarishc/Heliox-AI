# Heliox Observability & Monitoring

Phase 5 — Production reliability: tracing, metrics, logging, alerting.

## Overview

| Component | Purpose |
|-----------|---------|
| **OpenTelemetry** | Distributed tracing (when OTEL_ENABLED=true) |
| **Prometheus** | Request latency, error rate, throughput metrics |
| **Sentry** | Error monitoring and crash reporting |
| **Structured Logging** | JSON logs with correlation_id |
| **CloudWatch Alarms** | 5xx, CPU > 80%, Memory > 80% |

## Health Endpoints

| Endpoint | Purpose | K8s Probe |
|----------|---------|-----------|
| `GET /health` | Liveness — process is running | livenessProbe |
| `GET /liveness` | Same as /health | livenessProbe |
| `GET /ready` | Readiness — DB + Redis connected | readinessProbe |
| `GET /readiness` | Alias for /ready | readinessProbe |
| `GET /health/db` | Database-only health | — |
| `GET /api/v1/health` | Database, Redis, background worker (`celery`) and scheduler (`scheduler`) | — |
| `GET /metrics` | Prometheus metrics | — |

## Prometheus Metrics

```
heliox_http_requests_total{method, path_template, status_class}
heliox_http_request_duration_seconds{method, path_template}
heliox_http_errors_total{method, path_template}  # 5xx only
heliox_http_requests_in_flight{method}  # gauge
```

**Excluded paths** (not recorded, to avoid probe noise): `/health`, `/health/db`, `/api/v1/health`, `/liveness`, `/readiness`, `/ready`, `/metrics`, `/`

**Paths** are address patterns such as `/api/v1/teams/{team_id}`, never the address itself. Requests that match no pattern, or are refused before matching, count as `(no route)`.

**Several processes:** the Docker image runs several API processes, and each scrape reaches one. They add up their numbers through files in `PROMETHEUS_MULTIPROC_DIR`, which the image sets. The general `process_*` and `python_gc_*` metrics are not reported then. Set it too if you run `uvicorn --workers` another way.

**Scrape config:**
```yaml
scrape_configs:
  - job_name: 'heliox-api'
    metrics_path: /metrics
    static_configs:
      - targets: ['api:8000']
```

## Service levels and alerts

Over 30 days, 99.5% of requests don't fail on our side, and 95% answer within half a second. [`ops/prometheus/heliox-alerts.yml`](../ops/prometheus/heliox-alerts.yml) raises an alert when that is in danger:

| Alert | When | Severity |
|-------|------|----------|
| `HelioxApiDown` | No scrape has worked for 3 minutes | page |
| `HelioxManyRequestsFail` | More than 7.2% fail, over an hour and the last 5 minutes | page |
| `HelioxSomeRequestsFail` | More than 3% fail, over 6 hours and the last 30 minutes | ticket |
| `HelioxSlow` | More than 5% take over half a second, for 15 minutes (not counting the assistant, which waits for a language model) | ticket |

To use them, name the file under `rule_files` in Prometheus, keep the job name `heliox-api` from above, and have Alertmanager send `severity: page` to whoever is on call. CI tests the rules; to do it yourself:

```bash
docker run --rm -v "$PWD/ops/prometheus:/rules:ro" --entrypoint promtool prom/prometheus:v3.5.0 test rules /rules/heliox-alerts.test.yml
```

Each alert has an `action` that says where to look first.

## Checking from outside

Prometheus can't see a broken domain, certificate or web app, or a stopped worker or scheduler. [`scripts/synthetic_check.py`](../scripts/synthetic_check.py) can. It opens the sign-in page, asks the API about its database, Redis and workers, and reads with an API key:

```bash
HELIOX_API_KEY=... python3 scripts/synthetic_check.py --web https://app.example.com --api https://api.example.com
```

A stopped scheduler (Celery Beat) shows after 15 minutes: it leaves a mark in Redis each time it starts a job, at least every five minutes. `/api/v1/health` then says `degraded` with status 200, so the host doesn't restart a healthy API. An uptime monitor that looks only at the status code misses it.

Run it every five minutes from a machine outside the production network, against staging as well as production, and alert when it exits with 1 twice in a row. Use a full-access key of a team made for testing.

## Correlation IDs

Every request gets a correlation ID from:
1. `X-Correlation-ID` header (preferred)
2. `X-Request-ID` header
3. Auto-generated UUID

Response headers include:
- `X-Request-ID`
- `X-Correlation-ID`
- `X-Response-Time-Ms`

## Configuration

| Env Var | Default | Description |
|---------|---------|-------------|
| `SENTRY_DSN` | — | Sentry DSN (empty = disabled) |
| `SENTRY_ENVIRONMENT` | ENV | Sentry environment |
| `SENTRY_RELEASE` | — | Release version (git SHA, semver). Enables release tracking. |
| `OTEL_ENABLED` | false | Enable OpenTelemetry |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | http://localhost:4317 | OTLP endpoint |
| `LOG_JSON_FORMAT` | true | Structured JSON logs |

## Sentry Safety

- **Disabled in test:** Sentry does not initialize when `ENV=test`
- **Scrubbing:** `before_send` filters Authorization, X-API-Key, Cookie, and similar headers
- **Request bodies:** `max_request_body_size="never"` to avoid sending request payloads
- **Correlation IDs:** `request_id` and `correlation_id` attached as tags when capturing exceptions
- **Celery:** Sentry initializes in workers via `worker_init` signal; task failures are captured

## CloudWatch Alarms (Terraform)

Alarms are created in the ECS module:

- **heliox-{env}-api-cpu-high** — CPU > 80% for 2 periods
- **heliox-{env}-api-memory-high** — Memory > 80% for 2 periods
- **heliox-{env}-alb-5xx-errors** — 5xx count > 5 in 5 min

Set `alarm_sns_topic_arn` in terraform.tfvars for notifications.

## No Silent Failures

- **Sentry** captures unhandled exceptions
- **Prometheus** tracks 5xx via `heliox_http_errors_total`
- **CloudWatch** alarms fire on elevated error rate
- **Structured logs** include correlation_id for traceability
