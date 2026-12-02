"""Run with compose.yaml + compose.demo.yaml; verifies two failures then success."""

import os
import time
import uuid
from urllib.error import HTTPError

from client import request, setting

os.environ.setdefault("BASE_URL", "http://127.0.0.1:8000")
headers = {"X-API-Key": setting("API_KEY")}
# Destination names are unique; reuse the first demo destination on subsequent runs.
try:
    dest = request(
        "POST",
        "/api/destinations",
        {"name": "demo", "signing_secret": setting("WEBHOOK_SECRET")},
        user=None,
        headers=headers,
    )
    identity = dest["id"]
except HTTPError as exc:
    if exc.code != 409:
        raise
    rows = request("GET", "/api/deliveries?limit=1", user=None, headers=headers)
    if not rows:
        raise SystemExit("Demo destination exists with no deliveries; use a fresh demo database")
    identity = rows[0]["destination_id"]
event = request(
    "POST",
    "/api/events",
    {"destination_id": identity, "payload": {"type": "booking.created", "demo": True}},
    user=None,
    headers={**headers, "Idempotency-Key": uuid.uuid4().hex},
)
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    saved = request("GET", "/api/deliveries/" + event["id"], user=None, headers=headers)
    if saved["status"] in {"DELIVERED", "DEAD"}:
        break
    time.sleep(0.5)
assert saved["status"] == "DELIVERED", saved
assert [a["http_status"] for a in saved["history"]] == [503, 503, 204], saved
print("PASS: signed delivery failed twice, backed off and recovered; history persisted")
