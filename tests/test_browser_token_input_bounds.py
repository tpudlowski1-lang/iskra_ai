import os
import tempfile
import time
import unittest

from iskra.security.principal import Principal
from iskra.security.sqlite_credentials import SQLiteCredentialStore


class BrowserTokenInputBoundsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        path = os.path.join(self.temp_dir.name, "private", "credentials.sqlite3")
        self.store = SQLiteCredentialStore(path)
        self.principal = Principal("member-1", "tenant-1", frozenset({"member"}))
        issued = self.store.issue(self.principal)
        self.credential_id = issued.credential_id

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_session_rejects_oversized_session_token(self):
        with self.assertRaises(ValueError):
            self.store.create_browser_session(
                self.principal, self.credential_id, "s" * 513, "c" * 32,
                time.time() + 300,
            )

    def test_create_session_rejects_oversized_csrf_token(self):
        with self.assertRaises(ValueError):
            self.store.create_browser_session(
                self.principal, self.credential_id, "s" * 32, "c" * 513,
                time.time() + 300,
            )

    def test_csrf_rotation_rejects_oversized_tokens_without_writing(self):
        session_token = "s" * 32
        self.store.create_browser_session(
            self.principal, self.credential_id, session_token, "c" * 32,
            time.time() + 300,
        )
        self.assertFalse(
            self.store.rotate_browser_session_csrf(session_token, "n" * 513)
        )
        session = self.store.authenticate_browser_session(session_token)
        self.assertEqual(session.csrf_digest, self.store._digest("c" * 32))

    def test_create_session_accepts_maximum_supported_token_lengths(self):
        self.store.create_browser_session(
            self.principal, self.credential_id, "s" * 512, "c" * 512,
            time.time() + 300,
        )
        session = self.store.authenticate_browser_session("s" * 512)
        self.assertIsNotNone(session)
        self.assertEqual(session.csrf_digest, self.store._digest("c" * 512))

    def test_create_session_rejects_short_session_material(self):
        with self.assertRaises(ValueError):
            self.store.create_browser_session(
                self.principal, self.credential_id, "s" * 31, "c" * 32,
                time.time() + 300,
            )

    def test_csrf_rotation_rejects_oversized_session_token(self):
        self.assertFalse(
            self.store.rotate_browser_session_csrf("s" * 513, "c" * 32)
        )


if __name__ == "__main__":
    unittest.main()
