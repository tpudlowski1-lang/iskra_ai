"""Auditable candidate store; approval never writes to active knowledge."""
import hashlib
import ipaddress
import hmac
import json
import os
import sqlite3
import stat
import time
import uuid
from urllib.parse import urlsplit
from contextlib import closing

from iskra.storage.private_path import ensure_private_parent


class KnowledgeQuarantine:
    """Persist untrusted knowledge candidates outside the active knowledge graph."""

    def __init__(self, database_path):
        if not isinstance(database_path, str) or not database_path.strip():
            raise ValueError("database_path is required")
        self.database_path = os.path.abspath(database_path)
        ensure_private_parent(self.database_path)
        if os.path.lexists(self.database_path) and stat.S_ISLNK(os.lstat(self.database_path).st_mode):
            raise OSError("Quarantine database cannot be a symlink")
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        # sqlite3.Connection.__exit__ commits/rolls back but does not close.
        # closing() guarantees every short-lived operation releases its handle.
        return closing(connection)

    def _initialize(self):
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS knowledge_candidates (
                    candidate_id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('pending','approved','rejected')),
                    score REAL,
                    reviewer TEXT,
                    decision_note TEXT,
                    created_at REAL NOT NULL,
                    decided_at REAL
                )
            """)
        os.chmod(self.database_path, 0o600)

    @staticmethod
    def _validate_sources(sources):
        if not isinstance(sources, list) or not 1 <= len(sources) <= 2:
            raise ValueError("Exactly one or two sources are required")
        clean = []
        for source in sources:
            if not isinstance(source, dict):
                raise ValueError("Invalid source metadata")
            title, url, license_name = (source.get(k) for k in ("title", "url", "license"))
            if not all(isinstance(v, str) and v.strip() for v in (title, url, license_name)):
                raise ValueError("Source title, URL and licence are required")
            if len(title) > 300 or len(url) > 2048 or len(license_name) > 200:
                raise ValueError("Source metadata exceeds limits")
            normalized_url = url.strip()
            try:
                parsed_url = urlsplit(normalized_url)
                parsed_url.port  # Validate malformed/out-of-range ports.
            except ValueError as exc:
                raise ValueError("Source URL is invalid") from exc
            hostname = parsed_url.hostname
            try:
                ascii_hostname = hostname.encode("idna").decode("ascii") if hostname else ""
            except UnicodeError as exc:
                raise ValueError("Source URL hostname is invalid") from exc
            try:
                ipaddress.ip_address(ascii_hostname)
                is_ip_literal = True
            except ValueError:
                is_ip_literal = False
            labels = ascii_hostname.rstrip(".").split(".") if ascii_hostname else []
            valid_dns_name = not is_ip_literal and (
                len(ascii_hostname) <= 253
                and len(labels) >= 2
                and all(
                    1 <= len(label) <= 63
                    and label[0].isalnum()
                    and label[-1].isalnum()
                    and all(char.isalnum() or char == "-" for char in label)
                    for label in labels
                )
            )
            if (
                parsed_url.scheme.lower() != "https"
                or not valid_dns_name
                or parsed_url.username is not None
                or parsed_url.password is not None
            ):
                raise ValueError("Source URL must use HTTPS and a valid DNS hostname without embedded credentials")
            clean.append({"title": title.strip(), "url": normalized_url, "license": license_name.strip()})
        return clean

    def submit(self, content, sources):
        if not isinstance(content, str) or not content.strip() or len(content) > 20000:
            raise ValueError("Candidate content must contain 1..20000 characters")
        clean_sources = self._validate_sources(sources)
        candidate_id = uuid.uuid4().hex
        normalized = content.strip()
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        with self._connect() as db:
            db.execute(
                """INSERT INTO knowledge_candidates
                   (candidate_id, content, content_sha256, sources_json, state, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)""",
                (candidate_id, normalized, digest,
                 json.dumps(clean_sources, ensure_ascii=False), time.time()),
            )
        return self.get(candidate_id)

    def get(self, candidate_id):
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM knowledge_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        actual_digest = hashlib.sha256(result["content"].encode("utf-8")).hexdigest()
        if not hmac.compare_digest(actual_digest, result["content_sha256"]):
            raise ValueError("Candidate content integrity check failed")
        result["sources"] = json.loads(result.pop("sources_json"))
        return result

    def list_candidates(self, state="pending", limit=50):
        """Return a bounded review queue without exposing candidates to active retrieval."""
        if state not in ("pending", "approved", "rejected", "all"):
            raise ValueError("Invalid candidate state")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with self._connect() as db:
            if state == "all":
                rows = db.execute(
                    "SELECT candidate_id FROM knowledge_candidates ORDER BY created_at, candidate_id LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT candidate_id FROM knowledge_candidates WHERE state = ? ORDER BY created_at, candidate_id LIMIT ?",
                    (state, limit),
                ).fetchall()
        return [self.get(row["candidate_id"]) for row in rows]

    def decide(self, candidate_id, decision, reviewer, score, note=""):
        if decision not in ("approve", "reject"):
            raise ValueError("Decision must be approve or reject")
        if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 160:
            raise ValueError("A named reviewer is required")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise ValueError("Score must be between 0 and 1")
        if not isinstance(note, str) or len(note) > 2000:
            raise ValueError("Invalid decision note")
        if decision == "approve" and score < 0.8:
            raise ValueError("Candidate score is below approval threshold")
        state = "approved" if decision == "approve" else "rejected"
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT content, content_sha256 FROM knowledge_candidates "
                "WHERE candidate_id = ? AND state = 'pending'",
                (candidate_id,),
            ).fetchone()
            if current is None:
                db.rollback()
                raise ValueError("Candidate is missing or already decided")
            actual_digest = hashlib.sha256(current["content"].encode("utf-8")).hexdigest()
            if not hmac.compare_digest(actual_digest, current["content_sha256"]):
                db.rollback()
                raise ValueError("Candidate content integrity check failed")
            cursor = db.execute(
                """UPDATE knowledge_candidates
                   SET state = ?, score = ?, reviewer = ?, decision_note = ?, decided_at = ?
                   WHERE candidate_id = ? AND state = 'pending'""",
                (state, float(score), reviewer.strip(), note, time.time(), candidate_id),
            )
            if cursor.rowcount != 1:
                db.rollback()
                raise ValueError("Candidate is missing or already decided")
            db.commit()
        return self.get(candidate_id)
