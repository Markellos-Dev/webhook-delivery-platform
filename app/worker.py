import hashlib
import hmac
import logging
import signal
import time

import httpx

from .config import Settings
from .store import Store

log = logging.getLogger(__name__)


def signature(secret, timestamp, payload):
    signed = timestamp.encode() + b"." + payload.encode()
    return "sha256=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


def deliver_one(store, settings, client, now=None):
    claim = store.claim(time.time() if now is None else now, settings)
    if claim is None:
        return False
    # Check the operator allowlist again: old database rows cannot bypass current configuration.
    if claim["url"] not in settings.destinations.values():
        store.finish(
            claim, time.time() if now is None else now, settings, error="destination_disabled"
        )
        return True
    timestamp = str(int(time.time() if now is None else now))
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Id": claim["id"],
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": signature(claim["signing_secret"], timestamp, claim["payload"]),
    }
    status_code, error = None, None
    try:
        # Streaming avoids reading an unbounded response body. Redirects are never followed.
        with client.stream(
            "POST",
            claim["url"],
            content=claim["payload"].encode(),
            headers=headers,
            timeout=settings.timeout_seconds,
            follow_redirects=False,
        ) as response:
            status_code = response.status_code
    except httpx.HTTPError as exc:
        error = type(exc).__name__  # Do not log response content, URL credentials or secrets.
    store.finish(claim, time.time() if now is None else now, settings, status_code, error)
    log.info(
        "delivery=%s attempt=%s status=%s error=%s",
        claim["id"],
        claim["attempts"],
        status_code,
        error,
    )
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings.from_env()
    store = Store(settings.db_path)
    store.migrate()
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with httpx.Client(trust_env=False) as client:
        while not stopping:
            if not deliver_one(store, settings, client):
                time.sleep(0.5)


if __name__ == "__main__":
    main()
