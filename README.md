# Webhook Delivery Platform

[![Build and test](https://github.com/Markellos-Dev/webhook-delivery-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/Markellos-Dev/webhook-delivery-platform/actions/workflows/ci.yml)

A Python API and worker that deliver signed JSON events, retry failed requests, and recover work after a worker crash. Delivery history survives process restarts.

**Python 3.12 · FastAPI · SQLite WAL · HTTPX · pytest · Ruff · Docker · GitHub Actions**

## Try a complete local demo

Requires Docker Compose and Python 3 for the standard-library demo client:

```sh
cp .env.example .env
# Replace API_KEY and WEBHOOK_SECRET with different random values of at least 32 characters.
docker compose -f compose.yaml -f compose.demo.yaml up --build
python scripts/demo.py
```

PowerShell: `Copy-Item .env.example .env`. The optional demo receiver rejects the first two attempts, validates the HMAC signature on every request, then accepts the third. The client polls until delivery succeeds and asserts the persisted attempt history. API port 8000 binds to localhost; the receiver is reachable only inside the Compose network.

## Native development

```sh
python -m venv .venv
# Activate the virtual environment.
pip install -r requirements-dev.txt
pytest -q
ruff check .
ruff format --check .
```

Export `API_KEY` and `DESTINATION_URLS` (a JSON map such as `{"demo":"https://your-controlled-host.example/webhook"}`), then start these in separate terminals:

```sh
uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
python -m app.worker
```

Both processes must use the same `DATABASE_PATH` (default `data/webhooks.db`) and configuration. Uvicorn does not automatically load `.env`; export values explicitly. Docker Compose reads `.env` automatically. For a native receiver demo set `ALLOW_HTTP=true`, `DESTINATION_URLS={"demo":"http://127.0.0.1:9000/webhook"}`, and `WEBHOOK_SECRET`, then run `uvicorn app.demo_receiver:app --host 127.0.0.1 --port 9000` in a third terminal.

## API

Interactive documentation: `/docs`; OpenAPI: `/openapi.json`. Business endpoints require `X-API-Key`. `/health` is public.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/destinations` | Register a configured destination name and signing secret |
| POST | `/api/events` | Enqueue JSON with an `Idempotency-Key` header |
| GET | `/api/deliveries` | Paginated history; limit 1–100 |
| GET | `/api/deliveries/{id}` | Status and individual attempt history |
| POST | `/api/deliveries/{id}/retry` | Create a new delivery from a DEAD delivery, preserving original history |

Payloads are limited to 64 KiB after canonical JSON serialization. An idempotency key is scoped to a destination: same key and payload return the original delivery; changed payload returns 409. The static [OpenAPI snapshot](docs/openapi.json) is generated from the application.

## Delivery guarantees

```mermaid
stateDiagram-v2
  [*] --> PENDING
  PENDING --> IN_FLIGHT: worker claims lease
  IN_FLIGHT --> DELIVERED: HTTP 2xx
  IN_FLIGHT --> PENDING: failure with attempts remaining
  IN_FLIGHT --> DEAD: attempt budget exhausted
  IN_FLIGHT --> PENDING: expired lease with attempts remaining
```

Retries wait 2, 4, 8 and 16 seconds (bounded at 300 seconds if the attempt budget is increased). The default budget is five attempts. All non-2xx responses, redirects and network errors count as failures. Requests have a 10-second HTTPX timeout per I/O phase. Leases last 60 seconds. A slow/stalled request can still outlive its lease, so receivers must tolerate duplicates.

Claims run inside SQLite `BEGIN IMMEDIATE` transactions. Each claim has a unique token; stale workers cannot overwrite a newer claim's result. Expired attempts are recorded as `LEASE_EXPIRED` before work is reclaimed. This provides **at-least-once delivery**: a receiver might accept a request immediately before the worker crashes. Receivers should deduplicate successful events using `X-Webhook-Id`. A manual retry creates a new delivery ID and can intentionally cause a second business operation; investigate the previous outcome first.

## Signature verification

The worker sends `X-Webhook-Id`, `X-Webhook-Timestamp` (Unix seconds), and `X-Webhook-Signature`. The signature is `sha256=` followed by the HMAC-SHA256 hex digest of `timestamp + "." + exact_raw_body`. Verify the original bytes with a constant-time comparison, reject stale timestamps, then deduplicate the delivery ID. `app/demo_receiver.py` shows this process; it keeps deduplication in memory only for the local demo.

## Destination controls

Operators configure exact destination URLs through `DESTINATION_URLS`; API callers choose a name rather than supplying arbitrary network addresses. HTTPS is required unless explicitly opting into local HTTP. The worker rechecks the current allowlist, never follows redirects, ignores proxy environment variables, and does not read response bodies. Configure only controlled receivers; this is an operator allowlist, not a general-purpose URL sandbox.

Signing secrets are stored in the local database and never returned through the API. This single-operator demo does not include encrypted-at-rest secret management, key rotation, per-tenant authorization, ingress rate limiting or distributed queue infrastructure. Protect the host, use encrypted storage and an external secret store before broader use. Set an ingress body-size limit before exposing the API publicly; the application payload check happens after JSON parsing.

## Database, tests and AWS

`destination` owns delivery configuration, `delivery` owns payload/state/lease, and `delivery_attempt` records each attempt. Foreign keys and a `(destination_id,idempotency_key)` unique constraint enforce relationships. A due-work index supports polling. SQL migrations live under `app/migrations`, tracked with SQLite `user_version`.

Tests cover signatures, backoff/recovery, exhausted retries, manual retry history, crash recovery, stale-worker fencing, concurrent claims, idempotency, redirects, authorization, payload limits and destination removal. See [verification](docs/verification.md).

The [AWS deployment guide](docs/aws-deployment.md) uses a single EC2 host with EBS-backed Docker storage, ECR images and SSM access. SQLite WAL requires local disk; do not put this database on EFS or run separate copies across hosts. Moving to multiple hosts would require a server database or a queue such as SQS and a revised claim protocol.

## Interview walkthrough

Run the flaky receiver demo, inspect attempts, then explain the crash-between-send-and-commit window. Show the lease token check, discuss why “exactly once” is not promised, and outline a migration from SQLite to a distributed queue.
