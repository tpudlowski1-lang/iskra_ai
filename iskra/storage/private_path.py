"""Filesystem path validation for private SQLite stores."""
import os
import stat


def require_private_storage_platform():
    """Fail closed before creating files on unsupported platforms."""
    if not hasattr(os, "fchmod") or not hasattr(os, "O_NOFOLLOW"):
        raise OSError("Private SQLite storage requires POSIX permissions; Windows ACL support is not implemented")


def ensure_private_parent(database_path):
    """Create a private final parent while rejecting symlinks in every path component.

    The component walk uses lstat before creating each missing directory. This
    prevents ordinary symlink traversal during path preparation; it does not
    eliminate races against an untrusted process that can mutate ancestors.
    """
    require_private_storage_platform()
    parent = os.path.dirname(os.path.abspath(database_path))
    drive, tail = os.path.splitdrive(parent)
    current = drive + os.sep
    if parent == current:
        raise OSError("Baza danych nie może znajdować się bezpośrednio w katalogu głównym")
    for component in tail.split(os.sep):
        if not component:
            continue
        current = os.path.join(current, component)
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        metadata = os.lstat(current)
        reparse = getattr(metadata, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        )
        if reparse or stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise OSError("Ścieżka bazy danych zawiera symlink lub element niebędący katalogiem")

    metadata = os.stat(parent, follow_symlinks=False)
    if metadata.st_mode & stat.S_ISVTX and metadata.st_mode & 0o002:
        raise OSError("Baza danych nie może znajdować się bezpośrednio w katalogu współdzielonym")
    os.chmod(parent, 0o700)
    return parent


def experimental_windows_acl_enabled():
    return (
        os.name == "nt"
        and os.environ.get("ISKRA_EXPERIMENTAL_WINDOWS_ACL") == "1"
    )


def prepare_experimental_windows_database(database_path):
    if not experimental_windows_acl_enabled():
        raise OSError("Experimental Windows ACL is disabled")

    from iskra.storage.windows_acl import prepare_private_database
    return prepare_private_database(database_path)


def verify_experimental_windows_database(database_path):
    if experimental_windows_acl_enabled():
        from iskra.storage.windows_acl import verify_sqlite_files
        verify_sqlite_files(database_path)
