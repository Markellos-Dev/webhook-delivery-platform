"""Flaky local demo receiver; never use its in-memory deduplication in production."""

import hashlib
import hmac
import os
import time

from fastapi import FastAPI, Request, Response

app = FastAPI(title="Local flaky receiver")
attempts = {}
accepted = set()


@app.post("/webhook")
async def receive(request: Request):
    body = await request.body()
    timestamp = request.headers.get("X-Webhook-Timestamp", "")
    try:
        if abs(time.time() - int(timestamp)) > 300:
            return Response(status_code=401)
    except ValueError:
        return Response(status_code=401)
    expected = (
        "sha256="
        + hmac.new(
            os.environ["WEBHOOK_SECRET"].encode(), timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
    )
    if not hmac.compare_digest(expected, request.headers.get("X-Webhook-Signature", "")):
        return Response(status_code=401)
    identity = request.headers.get("X-Webhook-Id")
    if not identity:
        return Response(status_code=400)
    if identity in accepted:
        return Response(status_code=204)
    attempts[identity] = attempts.get(identity, 0) + 1
    if attempts[identity] < 3:
        return Response(status_code=503)
    accepted.add(identity)
    return Response(status_code=204)
