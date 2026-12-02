CREATE TABLE IF NOT EXISTS destination (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL,
  signing_secret TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery (
  id TEXT PRIMARY KEY,
  destination_id TEXT NOT NULL REFERENCES destination(id),
  idempotency_key TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  payload TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('PENDING','IN_FLIGHT','DELIVERED','DEAD')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at REAL NOT NULL,
  lease_until REAL,
  claim_token TEXT,
  created_at REAL NOT NULL,
  UNIQUE(destination_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_delivery_due ON delivery(status,next_attempt_at,lease_until);
CREATE TABLE IF NOT EXISTS delivery_attempt (
  id TEXT PRIMARY KEY,
  delivery_id TEXT NOT NULL REFERENCES delivery(id),
  attempt_number INTEGER NOT NULL,
  started_at REAL NOT NULL,
  finished_at REAL,
  outcome TEXT NOT NULL,
  http_status INTEGER,
  error TEXT,
  UNIQUE(delivery_id,attempt_number)
);
PRAGMA user_version=1;
