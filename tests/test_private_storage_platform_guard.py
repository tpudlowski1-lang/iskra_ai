import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from iskra.storage.private_path import ensure_private_parent

class PrivateStoragePlatformTests(unittest.TestCase):
    def test_unsupported_platform_creates_no_directory(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "private" / "store.db"
            with patch("iskra.storage.private_path.hasattr", return_value=False, create=True), patch.dict("os.environ", {"ISKRA_EXPERIMENTAL_WINDOWS_ACL": "0"}):
                with self.assertRaisesRegex(OSError, "Windows ACL"):
                    ensure_private_parent(str(target))
            self.assertFalse(target.parent.exists())

    def test_document_store_fails_closed(self):
        from iskra.documents.repository import SQLiteDocumentRepository, DocumentStorageError
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "private" / "store.db"
            with patch("iskra.storage.private_path.hasattr", return_value=False, create=True), patch.dict("os.environ", {"ISKRA_EXPERIMENTAL_WINDOWS_ACL": "0"}):
                with self.assertRaises(DocumentStorageError):
                    SQLiteDocumentRepository(str(target))
            self.assertFalse(target.parent.exists())

    def test_graph_store_fails_closed(self):
        from iskra.storage.sqlite import SQLiteGraphStore
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "private" / "store.db"
            with patch("iskra.storage.private_path.hasattr", return_value=False, create=True), patch.dict("os.environ", {"ISKRA_EXPERIMENTAL_WINDOWS_ACL": "0"}):
                with self.assertRaises(OSError):
                    SQLiteGraphStore(str(target), "test")
            self.assertFalse(target.parent.exists())

    def test_credential_store_fails_closed(self):
        from iskra.security.sqlite_credentials import SQLiteCredentialStore, CredentialStoreUnavailable
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "private" / "store.db"
            with patch("iskra.storage.private_path.hasattr", return_value=False, create=True), patch.dict("os.environ", {"ISKRA_EXPERIMENTAL_WINDOWS_ACL": "0"}):
                with self.assertRaises(CredentialStoreUnavailable):
                    SQLiteCredentialStore(str(target), csrf_secret="test-secret-not-for-production-only-123456")
            self.assertFalse(target.parent.exists())
