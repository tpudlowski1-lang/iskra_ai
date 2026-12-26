import os
import sqlite3
import tempfile
import unittest

from iskra.knowledge.quarantine import KnowledgeQuarantine


class KnowledgeQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeQuarantine(os.path.join(self.tmp.name, "private", "quarantine.sqlite3"))
        self.sources = [{"title": "Public specification", "url": "https://example.org/spec", "license": "CC-BY-4.0"}]

    def tearDown(self):
        self.tmp.cleanup()

    def test_candidate_is_persisted_pending_with_provenance(self):
        candidate = self.store.submit("A concise factual note.", self.sources)
        loaded = self.store.get(candidate["candidate_id"])
        self.assertEqual(loaded["state"], "pending")
        self.assertEqual(loaded["sources"], self.sources)
        self.assertEqual(loaded["content_sha256"], candidate["content_sha256"])
        self.assertEqual(os.stat(self.store.database_path).st_mode & 0o777, 0o600)

    def test_approval_requires_threshold_and_reviewer(self):
        candidate = self.store.submit("Candidate.", self.sources)
        with self.assertRaises(ValueError):
            self.store.decide(candidate["candidate_id"], "approve", "reviewer", 0.79)
        with self.assertRaises(ValueError):
            self.store.decide(candidate["candidate_id"], "approve", "", 0.95)
        approved = self.store.decide(candidate["candidate_id"], "approve", "owner", 0.95)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["reviewer"], "owner")
        self.assertIsNotNone(approved["decided_at"])

    def test_rejected_candidate_cannot_be_reopened_or_approved(self):
        candidate = self.store.submit("Candidate.", self.sources)
        self.store.decide(candidate["candidate_id"], "reject", "owner", 0.2)
        with self.assertRaises(ValueError):
            self.store.decide(candidate["candidate_id"], "approve", "owner", 1.0)

    def test_source_count_and_licence_are_mandatory(self):
        with self.assertRaises(ValueError):
            self.store.submit("Candidate.", [])
        with self.assertRaises(ValueError):
            self.store.submit("Candidate.", [{"title": "No licence", "url": "https://example.org"}])
        with self.assertRaises(ValueError):
            self.store.submit("Candidate.", self.sources * 3)

    def test_invalid_or_credential_bearing_source_urls_are_rejected(self):
        invalid_urls = (
            "http://example.org/spec",
            "https://",
            "https:///missing-host",
            "https://user:secret@example.org/spec",
            "https://example.org:invalid/spec",
            "https://bad host.example/spec",
            "https://bad\\host.example/spec",
            "https://bad_host.example/spec",
            "https://-bad.example/spec",
            "https://single-label/spec",
            "https://192.0.2.1/spec",
            "https://[2001:db8::1]/spec",
        )
        for url in invalid_urls:
            with self.subTest(url=url):
                source = [{"title": "Invalid source", "url": url, "license": "CC-BY-4.0"}]
                with self.assertRaises(ValueError):
                    self.store.submit("Candidate.", source)

    def test_valid_https_source_url_is_normalized(self):
        source = [{"title": "Valid source", "url": " https://example.org/spec ", "license": "CC-BY-4.0"}]
        candidate = self.store.submit("Candidate.", source)
        self.assertEqual(candidate["sources"][0]["url"], "https://example.org/spec")

    def test_review_queue_is_bounded_and_filters_state(self):
        pending = self.store.submit("Pending.", self.sources)
        rejected = self.store.submit("Rejected.", self.sources)
        self.store.decide(rejected["candidate_id"], "reject", "owner", 0.1)
        self.assertEqual([x["candidate_id"] for x in self.store.list_candidates()], [pending["candidate_id"]])
        self.assertEqual([x["candidate_id"] for x in self.store.list_candidates("rejected")], [rejected["candidate_id"]])
        with self.assertRaises(ValueError):
            self.store.list_candidates(limit=101)
        with self.assertRaises(ValueError):
            self.store.list_candidates(state="active")

    def test_unknown_candidate_is_not_created_by_decision(self):
        with self.assertRaises(ValueError):
            self.store.decide("missing", "approve", "owner", 1.0)

    def test_content_tampering_is_rejected_on_read(self):
        candidate = self.store.submit("Original candidate.", self.sources)
        db = sqlite3.connect(self.store.database_path)
        try:
            db.execute(
                "UPDATE knowledge_candidates SET content = ? WHERE candidate_id = ?",
                ("Tampered candidate.", candidate["candidate_id"]),
            )
            db.commit()
        finally:
            db.close()
        with self.assertRaisesRegex(ValueError, "integrity check failed"):
            self.store.get(candidate["candidate_id"])

    def test_tampered_candidate_cannot_be_approved(self):
        candidate = self.store.submit("Original candidate.", self.sources)
        db = sqlite3.connect(self.store.database_path)
        try:
            db.execute(
                "UPDATE knowledge_candidates SET content = ? WHERE candidate_id = ?",
                ("Tampered candidate.", candidate["candidate_id"]),
            )
            db.commit()
        finally:
            db.close()
        with self.assertRaisesRegex(ValueError, "integrity check failed"):
            self.store.decide(candidate["candidate_id"], "approve", "owner", 1.0)
        # A failed review must not transition the candidate to approved.
        with sqlite3.connect(self.store.database_path) as db:
            state = db.execute(
                "SELECT state FROM knowledge_candidates WHERE candidate_id = ?",
                (candidate["candidate_id"],),
            ).fetchone()[0]
        self.assertEqual(state, "pending")

    def test_connection_context_closes_sqlite_handle(self):
        with self.store._connect() as db:
            cursor = db.cursor()
        with self.assertRaises(sqlite3.ProgrammingError):
            cursor.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
