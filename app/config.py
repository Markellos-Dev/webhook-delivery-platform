import json
import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    db_path: str
    api_key: str
    destinations: dict[str, str]
    allow_http: bool = False
    max_attempts: int = 5
    lease_seconds: int = 60
    timeout_seconds: int = 10

    def __post_init__(self):
        if len(self.api_key) < 32:
            raise ValueError("API_KEY must contain at least 32 characters")
        if self.max_attempts < 1 or self.lease_seconds <= self.timeout_seconds:
            raise ValueError("Invalid retry/lease settings")
        for name, url in self.destinations.items():
            parsed = urlsplit(url)
            if (
                not name
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.fragment
            ):
                raise ValueError("Invalid destination configuration")
            if parsed.scheme != "https" and not (self.allow_http and parsed.scheme == "http"):
                raise ValueError("Destinations must use HTTPS; HTTP requires explicit local opt-in")

    @classmethod
    def from_env(cls):
        return cls(
            db_path=os.getenv("DATABASE_PATH", "data/webhooks.db"),
            api_key=os.environ["API_KEY"],
            destinations=json.loads(os.getenv("DESTINATION_URLS", "{}")),
            allow_http=os.getenv("ALLOW_HTTP", "false").lower() == "true",
        )
