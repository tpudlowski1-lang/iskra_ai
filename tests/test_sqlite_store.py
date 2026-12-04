import os
import stat
import tempfile
import unittest
from pathlib import Path

from iskra.storage.sqlite import SQLiteGraphStore


class SQLiteGraphStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        if os.name == "nt":
            from iskra.storage.windows_acl import create_private_directory
            self.root = create_private_directory(self.root / "private")
        self.db_path = str(self.root / "iskra.sqlite3")

    def create_test_symlink(self, target, link, directory=False):
        try:
            os.symlink(target, link, target_is_directory=directory)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symlink privilege unavailable")
            raise

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip_persists_graph_for_bound_tenant(self):
        store = SQLiteGraphStore(self.db_path, tenant_id="tenant-a")
        graph = {
            "neurons": {
                "n_logika": {"label": "Logika", "weight": 1.0, "created": 1.0},
                "n_test": {"label": "Test", "weight": 0.7, "created": 2.0},
            },
            "synapses": [{"from": "n_logika", "to": "n_test", "strength": 0.8}],
        }
        store.save(graph)
        self.assertEqual(store.load(), graph)

    def test_tenants_cannot_read_each_others_graphs(self):
        tenant_a = SQLiteGraphStore(self.db_path, tenant_id="tenant-a")
        tenant_b = SQLiteGraphStore(self.db_path, tenant_id="tenant-b")
        tenant_a.save({
            "neurons": {"private-a": {"label": "Poufne A", "weight": 0.9, "created": 1}},
            "synapses": [],
        })
        tenant_b.save({
            "neurons": {"private-b": {"label": "Poufne B", "weight": 0.8, "created": 2}},
            "synapses": [],
        })
        self.assertEqual(set(tenant_a.load()["neurons"]), {"private-a"})
        self.assertEqual(set(tenant_b.load()["neurons"]), {"private-b"})

    def test_invalid_graph_rolls_back_without_destroying_previous_snapshot(self):
        store = SQLiteGraphStore(self.db_path, tenant_id="tenant-a")
        original = {
            "neurons": {"n1": {"label": "Pierwotny", "weight": 0.5, "created": 1}},
            "synapses": [],
        }
        store.save(original)
        invalid = {
            "neurons": {"n2": {"label": "Nowy", "weight": 0.5, "created": 2}},
            "synapses": [{"from": "n2", "to": "missing", "strength": 0.5}],
        }
        with self.assertRaises(ValueError):
            store.save(invalid)
        self.assertEqual(store.load(), original)

    def test_database_file_and_parent_directory_are_private(self):
        SQLiteGraphStore(self.db_path, tenant_id="tenant-a")
        if os.name == "nt":
            from iskra.storage.windows_acl import verify_sqlite_files
            verify_sqlite_files(self.db_path)
        else:
            file_mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
            directory_mode = stat.S_IMODE(os.stat(self.root).st_mode)
            self.assertEqual(file_mode, 0o600)
            self.assertEqual(directory_mode, 0o700)

    def test_symlink_database_path_is_rejected_without_touching_target(self):
        target = str(self.root / "target.sqlite3")
        SQLiteGraphStore(target, tenant_id="tenant-a")
        before = os.stat(target).st_mode
        link = str(self.root / "linked.sqlite3")
        self.create_test_symlink(target, link)
        with self.assertRaises(OSError):
            SQLiteGraphStore(link, tenant_id="tenant-b")
        self.assertEqual(os.stat(target).st_mode, before)

    def test_symlink_parent_directory_is_rejected(self):
        real_parent = str(self.root / "real")
        os.mkdir(real_parent)
        linked_parent = str(self.root / "linked")
        self.create_test_symlink(real_parent, linked_parent, True)
        path = str(Path(linked_parent) / "graph.sqlite3")
        with self.assertRaises(OSError):
            SQLiteGraphStore(path, tenant_id="tenant-a")
        self.assertFalse(os.path.exists(str(Path(real_parent) / "graph.sqlite3")))

    def test_symlink_ancestor_is_rejected_before_creating_descendants(self):
        real_root = self.root / "real-root"
        real_root.mkdir()
        linked_root = self.root / "linked-root"
        self.create_test_symlink(real_root, linked_root, True)
        database = linked_root / "new-private-dir" / "graph.sqlite3"
        with self.assertRaises(OSError):
            SQLiteGraphStore(str(database), tenant_id="tenant-a")
        self.assertFalse((real_root / "new-private-dir").exists())

    def test_tenant_scope_cannot_be_reassigned(self):
        store = SQLiteGraphStore(self.db_path, tenant_id="tenant-a")
        with self.assertRaises(AttributeError):
            store.tenant_id = "tenant-b"

    def test_empty_tenant_id_is_rejected(self):
        with self.assertRaises(ValueError):
            SQLiteGraphStore(self.db_path, tenant_id=" ")


if __name__ == "__main__":
    unittest.main(verbosity=2)
