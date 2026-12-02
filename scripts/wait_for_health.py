"""Wait for a local service before running the live API demonstration."""

import os
import time
from http.client import HTTPException
from urllib.error import URLError
from urllib.request import urlopen

base = os.getenv("BASE_URL", "http://127.0.0.1:8000")
deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    try:
        with urlopen(base + "/health", timeout=2) as response:
            if response.status == 200:
                print("API ready")
                break
    except (URLError, OSError, HTTPException):
        pass
    time.sleep(0.5)
else:
    raise SystemExit("API did not become healthy within 90 seconds")
