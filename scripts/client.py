"""Standard-library demo client; reads local .env without printing credentials."""

import base64
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen


def setting(name):
    if name in os.environ:
        return os.environ[name]
    path = Path(__file__).resolve().parents[1] / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit("Set " + name + " in the environment or local .env")


def request(method, path, body=None, user="admin", headers=None, raw=None):
    port = "8000" if "API_KEY" in os.environ else "8080"
    base = os.getenv("BASE_URL", "http://127.0.0.1:" + port)
    outgoing = dict(headers or {})
    if user:
        password = setting("ADMIN_PASSWORD" if user == "admin" else "MEMBER_PASSWORD")
        token = base64.b64encode((user + ":" + password).encode()).decode()
        outgoing["Authorization"] = "Basic " + token
    if body is not None:
        raw = json.dumps(body).encode()
        outgoing["Content-Type"] = "application/json"
    with urlopen(
        Request(base + path, data=raw, headers=outgoing, method=method), timeout=20
    ) as response:
        return json.load(response)
