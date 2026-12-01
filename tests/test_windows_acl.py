import os
import sys
import sqlite3
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows NTFS ACL tests",
)

if sys.platform == "win32":
    from iskra.storage.windows_acl import (
        create_private_directory,
        verify_private_acl,
        verify_sqlite_files,
    )


@pytest.fixture
def private_directory(tmp_path):
    return create_private_directory(
        tmp_path / ("private-" + uuid.uuid4().hex)
    )


def test_private_directory(private_directory):
    assert verify_private_acl(private_directory).is_dir()


def test_existing_directory_rejected(private_directory):
    with pytest.raises(FileExistsError):
        create_private_directory(private_directory)


def test_sqlite_database_and_sidecars(private_directory):
    database = private_directory / "test.db"
    connection = sqlite3.connect(database)

    try:
        assert connection.execute(
            "PRAGMA journal_mode=WAL"
        ).fetchone()[0] == "wal"

        connection.execute("CREATE TABLE test(id INTEGER)")
        connection.execute("INSERT INTO test VALUES (1)")
        connection.commit()

        assert Path(str(database) + "-wal").exists()
        assert Path(str(database) + "-shm").exists()

        verify_sqlite_files(database)

        assert connection.execute(
            "SELECT id FROM test"
        ).fetchone() == (1,)
    finally:
        connection.close()


def test_hardlink_rejected(private_directory):
    original = private_directory / "original.db"
    original.write_bytes(b"test")

    linked = private_directory / "linked.db"
    os.link(original, linked)

    with pytest.raises(OSError, match="Hard-linked"):
        verify_private_acl(linked)


def test_directory_as_database_rejected(private_directory):
    database = create_private_directory(
        private_directory / "invalid.db"
    )

    with pytest.raises(OSError):
        verify_sqlite_files(database)


def test_untrusted_principal_rejected(private_directory):
    import win32security
    import ntsecuritycon

    descriptor = win32security.GetNamedSecurityInfo(
        str(private_directory),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION,
    )

    dacl = descriptor.GetSecurityDescriptorDacl()

    everyone = win32security.ConvertStringSidToSid(
        "S-1-1-0"
    )

    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION,
        ntsecuritycon.FILE_GENERIC_READ,
        everyone,
    )

    win32security.SetNamedSecurityInfo(
        str(private_directory),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION,
        None, None, dacl, None,
    )

    with pytest.raises(PermissionError):
        verify_private_acl(private_directory)


@pytest.mark.parametrize("path", [
    r"\\server\share\test.db",
    r"\\?\F:\test.db",
    r"F:\test.db:stream",
    "F:/",
])
def test_unsafe_windows_paths(path):
    from iskra.storage.windows_acl import require_local_ntfs

    with pytest.raises(OSError):
        require_local_ntfs(path)


def test_unprotected_directory_rejected(private_directory):
    import win32security

    child = private_directory / "inherited"
    child.mkdir()

    with pytest.raises(PermissionError, match="protected"):
        verify_private_acl(child)


def test_prepare_private_database(private_directory):
    from iskra.storage.windows_acl import prepare_private_database

    database = private_directory / "prepared.db"
    assert prepare_private_database(database) == database
    assert database.is_file()
    verify_sqlite_files(database)


def test_prepare_new_private_parent(private_directory):
    from iskra.storage.windows_acl import prepare_private_database

    database = private_directory / "new" / "prepared.db"
    assert prepare_private_database(database) == database
    verify_private_acl(database.parent)
    verify_sqlite_files(database)


def test_prepare_rejects_unprotected_parent(private_directory):
    from iskra.storage.windows_acl import prepare_private_database

    parent = private_directory / "unprotected"
    parent.mkdir()
    database = parent / "rejected.db"

    with pytest.raises(PermissionError):
        prepare_private_database(database)

    assert not database.exists()
