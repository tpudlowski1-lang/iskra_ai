import os
import tempfile
import time
import unittest

from iskra.security.principal import Principal
from iskra.security.sqlite_credentials import (
    CredentialStoreUnavailable,
    SQLiteCredentialStore,
)


class SQLiteCredentialStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp_dir.name, "secrets", "credentials.sqlite3")
        self.store = SQLiteCredentialStore(self.path)
        self.principal = Principal("member-17", "tenant-blue", frozenset({"member"}))

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_issue_and_authenticate_round_trip(self):
        issued = self.store.issue(self.principal)
        self.assertEqual(self.store.authenticate(issued.token), self.principal)
        self.assertNotEqual(issued.token, issued.credential_id)

    def test_database_never_contains_plaintext_token(self):
        issued = self.store.issue(self.principal)
        with open(self.path, "rb") as handle:
            database = handle.read()
        self.assertNotIn(issued.token.encode(), database)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_unknown_malformed_and_oversized_tokens_fail_closed(self):
        self.assertIsNone(self.store.authenticate("unknown"))
        self.assertIsNone(self.store.authenticate(""))
        self.assertIsNone(self.store.authenticate(None))
        self.assertIsNone(self.store.authenticate("x" * 513))

    def test_expiry_is_enforced(self):
        issued = self.store.issue(self.principal, expires_at=4_000_000_000)
        self.assertEqual(self.store.authenticate(issued.token, now=3_999_999_999), self.principal)
        self.assertIsNone(self.store.authenticate(issued.token, now=4_000_000_000))

    def test_expired_credentials_cannot_be_issued(self):
        with self.assertRaises(ValueError):
            self.store.issue(self.principal, expires_at=1)

    def test_revocation_is_immediate_and_idempotent(self):
        issued = self.store.issue(self.principal)
        self.assertTrue(self.store.revoke(issued.credential_id))
        self.assertIsNone(self.store.authenticate(issued.token))
        self.assertFalse(self.store.revoke(issued.credential_id))

    def test_non_principal_cannot_be_issued_a_credential(self):
        with self.assertRaises(TypeError):
            self.store.issue({"subject": "member", "tenant_id": "tenant-blue"})

    def test_credential_ids_have_cli_safe_prefix(self):
        issued = self.store.issue(self.principal)
        self.assertTrue(issued.credential_id.startswith("cred_"))

    def test_issue_writes_audit_event_without_token_material(self):
        issued = self.store.issue(self.principal, actor="operator-7")
        events = self.store.list_audit_events()
        self.assertEqual(events[0]["event_type"], "credential_issued")
        self.assertEqual(events[0]["credential_id"], issued.credential_id)
        self.assertEqual(events[0]["actor"], "operator-7")
        self.assertNotIn("token", events[0])
        self.assertNotIn("token_digest", events[0])

    def test_revoke_writes_audit_event(self):
        issued = self.store.issue(self.principal)
        self.assertTrue(self.store.revoke(issued.credential_id, actor="operator-8"))
        event = next(
            item for item in self.store.list_audit_events()
            if item["event_type"] == "credential_revoked"
        )
        self.assertEqual(event["credential_id"], issued.credential_id)
        self.assertEqual(event["actor"], "operator-8")

    def test_rotation_atomically_replaces_token_and_preserves_principal(self):
        issued = self.store.issue(self.principal, expires_at=4_000_000_000)
        rotated = self.store.rotate(issued.credential_id, actor="operator-9")
        self.assertIsNone(self.store.authenticate(issued.token))
        self.assertEqual(self.store.authenticate(rotated.token), self.principal)
        self.assertEqual(rotated.expires_at, 4_000_000_000)
        event = next(
            item for item in self.store.list_audit_events()
            if item["event_type"] == "credential_rotated"
        )
        self.assertEqual(event["credential_id"], issued.credential_id)
        self.assertEqual(event["related_credential_id"], rotated.credential_id)
        self.assertEqual(event["actor"], "operator-9")

    def test_rotation_can_reduce_but_never_escalate_roles(self):
        admin_principal = Principal(
            "tenant-admin", "tenant-blue", frozenset({"admin", "member"})
        )
        issued = self.store.issue(admin_principal)
        with self.assertRaises(ValueError):
            self.store.rotate(issued.credential_id, roles={"admin", "member", "owner"})
        self.assertEqual(self.store.authenticate(issued.token), admin_principal)
        rotated = self.store.rotate(issued.credential_id, roles={"member"})
        self.assertEqual(
            self.store.authenticate(rotated.token),
            Principal("tenant-admin", "tenant-blue", frozenset({"member"})),
        )

    def test_rotation_failure_does_not_revoke_old_credential(self):
        issued = self.store.issue(self.principal)
        with self.assertRaises(ValueError):
            self.store.rotate(issued.credential_id, roles={"admin"})
        self.assertEqual(self.store.authenticate(issued.token), self.principal)

    def test_rotation_rejects_revoked_credentials(self):
        issued = self.store.issue(self.principal, expires_at=4_000_000_000)
        self.store.revoke(issued.credential_id)
        with self.assertRaises(ValueError):
            self.store.rotate(issued.credential_id)

    def test_rotation_rejects_expired_credentials(self):
        issued = self.store.issue(self.principal)
        with self.store._connection() as connection:
            with connection:
                connection.execute(
                    "UPDATE api_credentials SET expires_at = 1 WHERE credential_id = ?",
                    (issued.credential_id,),
                )
        with self.assertRaises(ValueError):
            self.store.rotate(issued.credential_id)

    def test_audit_limit_is_bounded(self):
        with self.assertRaises(ValueError):
            self.store.list_audit_events(limit=0)
        with self.assertRaises(ValueError):
            self.store.list_audit_events(limit=501)

    def test_invalid_actor_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.issue(self.principal, actor="bad\x01operator")

    def test_invalid_database_path_is_rejected(self):
        with self.assertRaises(ValueError):
            SQLiteCredentialStore(":memory:")

    def test_credential_database_parent_must_be_private(self):
        parent = os.path.join(self.temp_dir.name, "shared")
        os.makedirs(parent, mode=0o755)
        os.chmod(parent, 0o755)
        with self.assertRaises(CredentialStoreUnavailable):
            SQLiteCredentialStore(os.path.join(parent, "credentials.sqlite3"))

    def test_symbolic_link_parent_directory_is_rejected(self):
        real_parent = os.path.join(self.temp_dir.name, "real-private")
        os.mkdir(real_parent, 0o700)
        linked_parent = os.path.join(self.temp_dir.name, "linked-private")
        try:
            os.symlink(real_parent, linked_parent)
        except (AttributeError, NotImplementedError, OSError):
            self.skipTest("Symlinks are unavailable on this platform")
        with self.assertRaises(CredentialStoreUnavailable):
            SQLiteCredentialStore(os.path.join(linked_parent, "credentials.sqlite3"))

    def test_hard_linked_database_file_is_rejected(self):
        parent = os.path.join(self.temp_dir.name, "secrets")
        os.makedirs(parent, mode=0o700, exist_ok=True)
        target = os.path.join(self.temp_dir.name, "external.sqlite3")
        with open(target, "wb") as handle:
            handle.write(b"not a database")
        os.chmod(target, 0o600)
        linked = os.path.join(parent, "credentials.sqlite3")
        try:
            os.link(target, linked)
        except (AttributeError, NotImplementedError, OSError):
            self.skipTest("Hard links are unavailable on this platform")
        with self.assertRaises(CredentialStoreUnavailable):
            SQLiteCredentialStore(linked)

    def test_symbolic_link_database_path_is_rejected(self):
        target = os.path.join(self.temp_dir.name, "target.sqlite3")
        with open(target, "wb") as handle:
            handle.write(b"not a database")
        link = os.path.join(self.temp_dir.name, "linked.sqlite3")
        try:
            os.symlink(target, link)
        except (AttributeError, NotImplementedError, OSError):
            self.skipTest("Symlinks are unavailable on this platform")
        with self.assertRaises(CredentialStoreUnavailable):
            SQLiteCredentialStore(link)


    def test_legacy_persistent_system_tenant_credential_is_rejected(self):
        issued = self.store.issue(
            Principal("legacy-system", "tenant-before-migration", frozenset({"admin"}))
        )
        with self.store._connection() as connection:
            with connection:
                connection.execute(
                    "UPDATE api_credentials SET tenant_id = ? WHERE credential_id = ?",
                    ("system", issued.credential_id),
                )
        self.assertIsNone(self.store.authenticate(issued.token))

    def test_reserved_system_tenant_cannot_receive_persistent_credential(self):
        system_like = Principal("forged-admin", "system", frozenset({"admin"}))
        with self.assertRaisesRegex(ValueError, "tenant system"):
            self.store.issue(system_like)



    def test_browser_session_persists_only_csrf_digest(self):
        issued = self.store.issue(self.principal)
        session_token = "s" * 48
        csrf_token = "c" * 48
        self.store.create_browser_session(
            self.principal, issued.credential_id, session_token,
            csrf_token, time.time() + 3600,
        )
        with self.store._connection() as connection:
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(browser_sessions)"
                )
            }
            row = connection.execute(
                "SELECT csrf_digest FROM browser_sessions"
            ).fetchone()
        self.assertNotIn("csrf_token", columns)
        self.assertEqual(row["csrf_digest"], self.store._digest(csrf_token))
        session = self.store.authenticate_browser_session(session_token)
        self.assertIsNotNone(session)
        self.assertIsNone(session.csrf_token)
        with open(self.path, "rb") as handle:
            database = handle.read()
        self.assertNotIn(csrf_token.encode(), database)

    def test_legacy_plaintext_csrf_column_is_scrubbed_and_removed(self):
        issued = self.store.issue(self.principal)
        session_token = "s" * 48
        legacy_csrf = "legacy-csrf-secret-" + ("x" * 40)
        self.store.create_browser_session(
            self.principal, issued.credential_id, session_token,
            "c" * 48, time.time() + 3600,
        )
        with self.store._connection() as connection:
            with connection:
                connection.execute(
                    "ALTER TABLE browser_sessions ADD COLUMN csrf_token TEXT NOT NULL DEFAULT ''"
                )
                connection.execute(
                    "UPDATE browser_sessions SET csrf_token = ?",
                    (legacy_csrf,),
                )
        self.store = SQLiteCredentialStore(self.path)
        with self.store._connection() as connection:
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(browser_sessions)"
                )
            }
        self.assertNotIn("csrf_token", columns)
        with open(self.path, "rb") as handle:
            database = handle.read()
        self.assertNotIn(legacy_csrf.encode(), database)
        self.assertIsNotNone(self.store.authenticate_browser_session(session_token))

if __name__ == "__main__":
    unittest.main()
