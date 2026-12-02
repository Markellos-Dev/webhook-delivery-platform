import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.store import Conflict, Store
from app.worker import deliver_one

KEY = "test-api-key-at-least-thirty-two-characters"
SECRET = "test-signing-secret-at-least-thirty-two-characters"


@pytest.fixture
def setup(tmp_path):
    settings = Settings(str(tmp_path / "test.db"), KEY, {"demo": "https://receiver.example/hook"})
    store = Store(settings.db_path)
    store.migrate()
    dest = store.create_destination("demo", settings.destinations["demo"], SECRET)
    return settings, store, dest


def enqueue(store, dest, key="event-1"):
    return store.enqueue(dest["id"], key, {"type": "booking.created", "amount": "12.34"})


def test_success_and_signature(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)

    def receive(request):
        timestamp = request.headers["X-Webhook-Timestamp"]
        expected = (
            "sha256="
            + hmac.new(
                SECRET.encode(), timestamp.encode() + b"." + request.content, hashlib.sha256
            ).hexdigest()
        )
        assert hmac.compare_digest(request.headers["X-Webhook-Signature"], expected)
        assert request.headers["X-Webhook-Id"] == event["id"]
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(receive)) as client:
        assert deliver_one(store, settings, client, now=event["created_at"] + 1)
    saved = store.get(event["id"])
    assert saved["status"] == "DELIVERED"
    assert saved["history"][0]["outcome"] == "SUCCESS"


def test_backoff_then_recovery(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    now = event["created_at"] + 1
    codes = iter([503, 204])
    with httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(next(codes)))
    ) as client:
        assert deliver_one(store, settings, client, now)
        assert store.get(event["id"])["status"] == "PENDING"
        assert not deliver_one(store, settings, client, now + 1)
        assert deliver_one(store, settings, client, now + 2)
    assert store.get(event["id"])["status"] == "DELIVERED"
    assert len(store.get(event["id"])["history"]) == 2


def test_timeout_exhausts_retries_and_manual_retry_preserves_history(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    now = event["created_at"] + 1

    def timeout(request):
        raise httpx.ReadTimeout("sensitive response text", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        for _ in range(settings.max_attempts):
            deliver_one(store, settings, client, now)
            now += 1000
    old = store.get(event["id"])
    assert old["status"] == "DEAD"
    assert old["history"][0]["error"] == "ReadTimeout"
    new = store.retry(event["id"])
    assert new["id"] != event["id"]
    assert new["status"] == "PENDING"
    assert len(store.get(event["id"])["history"]) == 5


def test_worker_restart_recovers_expired_lease_and_fences_old_worker(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    now = event["created_at"] + 1
    first = store.claim(now, settings)
    assert store.claim(now + 1, settings) is None
    restarted = Store(settings.db_path)
    second = restarted.claim(now + settings.lease_seconds, settings)
    assert second["id"] == first["id"]
    assert second["claim_token"] != first["claim_token"]
    assert not store.finish(first, now + 61, settings, 204)
    assert restarted.finish(second, now + 62, settings, 204)
    saved = store.get(event["id"])
    assert saved["status"] == "DELIVERED"
    assert saved["history"][0]["outcome"] == "LEASE_EXPIRED"


def test_concurrent_claim_is_exclusive(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store.claim(event["created_at"] + 1, settings), range(8)))
    assert sum(r is not None for r in results) == 1


def test_idempotency_same_payload_and_conflict(setup):
    _settings, store, dest = setup
    first = enqueue(store, dest)
    assert enqueue(store, dest)["id"] == first["id"]
    with pytest.raises(Conflict):
        store.enqueue(dest["id"], "event-1", {"different": True})


def test_redirect_is_a_failure(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    requests = []

    def redirect(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        deliver_one(store, settings, client, event["created_at"] + 1)
    assert len(requests) == 1
    assert store.get(event["id"])["status"] == "PENDING"


def test_api_auth_validation_and_no_secret_leak(setup):
    settings, store, dest = setup
    with TestClient(create_app(settings, store)) as api:
        assert api.get("/health").status_code == 200
        assert api.get("/api/deliveries").status_code == 401
        headers = {"X-API-Key": KEY, "Idempotency-Key": "api-event"}
        assert (
            api.post(
                "/api/destinations",
                headers=headers,
                json={"name": "unapproved", "signing_secret": SECRET},
            ).status_code
            == 400
        )
        created = api.post(
            "/api/events",
            headers=headers,
            json={"destination_id": dest["id"], "payload": {"hello": "world"}},
        )
        assert created.status_code == 202
        assert SECRET not in created.text
        assert api.get("/api/deliveries?limit=101", headers=headers).status_code == 422
        assert (
            api.post(
                "/api/deliveries/" + created.json()["id"] + "/retry", headers=headers
            ).status_code
            == 409
        )
        assert api.get("/api/deliveries/missing", headers=headers).status_code == 404
        huge = api.post(
            "/api/events",
            headers={**headers, "Idempotency-Key": "huge"},
            json={"destination_id": dest["id"], "payload": {"data": "a" * 65537}},
        )
        assert huge.status_code == 413


def test_configuration_rejects_insecure_defaults(tmp_path):
    with pytest.raises(ValueError):
        Settings(str(tmp_path / "x"), "short", {})
    with pytest.raises(ValueError):
        Settings(str(tmp_path / "x"), KEY, {"bad": "http://example.com"})


def test_destination_removed_from_allowlist_is_not_contacted(setup):
    settings, store, dest = setup
    event = enqueue(store, dest)
    disabled = Settings(settings.db_path, KEY, {})

    def unexpected(request):
        raise AssertionError("Network must not be used")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        assert deliver_one(store, disabled, client, event["created_at"] + 1)
    assert store.get(event["id"])["history"][0]["error"] == "destination_disabled"
