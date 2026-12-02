import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def migrate(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 1:
                raise RuntimeError("Database schema is newer than this application")
            if version == 0:
                sql = Path(__file__).with_name("migrations").joinpath("001_initial.sql").read_text()
                db.executescript("BEGIN IMMEDIATE;\n" + sql + "\nCOMMIT;")

    def create_destination(self, name, url, secret):
        identity = str(uuid.uuid4())
        try:
            with self.connection() as db:
                db.execute(
                    "INSERT INTO destination VALUES (?,?,?,?,?)",
                    (identity, name, url, secret, time.time()),
                )
        except sqlite3.IntegrityError as exc:
            raise Conflict("Destination name already exists") from exc
        return {"id": identity, "name": name, "url": url}

    def enqueue(self, destination_id, key, payload):
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if len(body.encode()) > 65536:
            raise ValueError("Payload exceeds 64 KiB")
        digest = hashlib.sha256(body.encode()).hexdigest()
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM destination WHERE id=?", (destination_id,)).fetchone():
                raise Missing("Destination not found")
            old = db.execute(
                "SELECT * FROM delivery WHERE destination_id=? AND idempotency_key=?",
                (destination_id, key),
            ).fetchone()
            if old:
                if old["content_hash"] != digest:
                    raise Conflict("Idempotency key already used for a different payload")
                return self.public_delivery(old)
            identity = str(uuid.uuid4())
            db.execute(
                "INSERT INTO delivery(id,destination_id,idempotency_key,content_hash,payload,status,next_attempt_at,created_at) VALUES (?,?,?,?,?,'PENDING',?,?)",
                (identity, destination_id, key, digest, body, now, now),
            )
            return self.public_delivery(
                db.execute("SELECT * FROM delivery WHERE id=?", (identity,)).fetchone()
            )

    @staticmethod
    def public_delivery(row):
        return {
            k: row[k]
            for k in ("id", "destination_id", "status", "attempts", "next_attempt_at", "created_at")
        }

    def get(self, identity):
        with self.connection() as db:
            row = db.execute("SELECT * FROM delivery WHERE id=?", (identity,)).fetchone()
            if not row:
                raise Missing("Delivery not found")
            result = self.public_delivery(row)
            result["history"] = [
                dict(r)
                for r in db.execute(
                    "SELECT attempt_number,started_at,finished_at,outcome,http_status,error FROM delivery_attempt WHERE delivery_id=? ORDER BY attempt_number",
                    (identity,),
                )
            ]
            return result

    def list_deliveries(self, limit, offset):
        with self.connection() as db:
            return [
                self.public_delivery(r)
                for r in db.execute(
                    "SELECT * FROM delivery ORDER BY created_at,id LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]

    def claim(self, now, settings):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            # A crashed worker's last attempt remains visible, and cannot be overwritten by a stale worker.
            expired = db.execute(
                "SELECT id,claim_token,attempts FROM delivery WHERE status='IN_FLIGHT' AND lease_until<=?",
                (now,),
            ).fetchall()
            for row in expired:
                db.execute(
                    "UPDATE delivery_attempt SET outcome='LEASE_EXPIRED',finished_at=? WHERE id=? AND outcome='STARTED'",
                    (now, row["claim_token"]),
                )
                status = "DEAD" if row["attempts"] >= settings.max_attempts else "PENDING"
                db.execute(
                    "UPDATE delivery SET status=?,claim_token=NULL,lease_until=NULL,next_attempt_at=? WHERE id=?",
                    (status, now, row["id"]),
                )
            row = db.execute(
                "SELECT d.*,t.url,t.signing_secret FROM delivery d JOIN destination t ON t.id=d.destination_id WHERE d.status='PENDING' AND d.next_attempt_at<=? ORDER BY d.next_attempt_at,d.created_at,d.id LIMIT 1",
                (now,),
            ).fetchone()
            if not row:
                return None
            claim = dict(row)
            claim["claim_token"] = str(uuid.uuid4())
            claim["attempts"] += 1
            db.execute(
                "UPDATE delivery SET status='IN_FLIGHT',attempts=?,claim_token=?,lease_until=? WHERE id=?",
                (
                    claim["attempts"],
                    claim["claim_token"],
                    now + settings.lease_seconds,
                    claim["id"],
                ),
            )
            db.execute(
                "INSERT INTO delivery_attempt(id,delivery_id,attempt_number,started_at,outcome) VALUES (?,?,?,?,'STARTED')",
                (claim["claim_token"], claim["id"], claim["attempts"], now),
            )
            return claim

    def finish(self, claim, now, settings, status_code=None, error=None):
        success = status_code is not None and 200 <= status_code < 300
        state = (
            "DELIVERED"
            if success
            else ("DEAD" if claim["attempts"] >= settings.max_attempts else "PENDING")
        )
        backoff = min(300, 2 ** claim["attempts"])
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE delivery SET status=?,next_attempt_at=?,claim_token=NULL,lease_until=NULL WHERE id=? AND status='IN_FLIGHT' AND claim_token=?",
                (state, now + backoff, claim["id"], claim["claim_token"]),
            ).rowcount
            if changed:
                db.execute(
                    "UPDATE delivery_attempt SET finished_at=?,outcome=?,http_status=?,error=? WHERE id=?",
                    (
                        now,
                        "SUCCESS" if success else "FAILED",
                        status_code,
                        error,
                        claim["claim_token"],
                    ),
                )
            return bool(changed)

    def retry(self, identity):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM delivery WHERE id=?", (identity,)).fetchone()
            if not row:
                raise Missing("Delivery not found")
            if row["status"] != "DEAD":
                raise Conflict("Only DEAD deliveries can be manually retried")
            # A retry starts a new delivery while retaining the complete original attempt history.
            old = db.execute("SELECT * FROM delivery WHERE id=?", (identity,)).fetchone()
            new_id = str(uuid.uuid4())
            now = time.time()
            db.execute(
                "INSERT INTO delivery(id,destination_id,idempotency_key,content_hash,payload,status,next_attempt_at,created_at) VALUES (?,?,?,?,?,'PENDING',?,?)",
                (
                    new_id,
                    old["destination_id"],
                    "retry-" + new_id,
                    old["content_hash"],
                    old["payload"],
                    now,
                    now,
                ),
            )
            return self.public_delivery(
                db.execute("SELECT * FROM delivery WHERE id=?", (new_id,)).fetchone()
            )
