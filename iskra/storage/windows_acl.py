"""Windows NTFS ACL primitives for private SQLite storage."""

import os
import stat
from pathlib import Path

import win32api
import win32file
import win32con
import win32security
import ntsecuritycon


def current_user_sid():
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_QUERY,
    )
    try:
        return win32security.GetTokenInformation(
            token, win32security.TokenUser
        )[0]
    finally:
        token.Close()


def trusted_sids():
    return (
        current_user_sid(),
        win32security.CreateWellKnownSid(
            win32security.WinLocalSystemSid, None
        ),
    )



def require_local_ntfs(path):
    raw = os.fspath(path)
    drive, tail = os.path.splitdrive(raw)

    if raw.startswith(("\\\\", "//")):
        raise OSError("Network and device paths rejected")

    if ":" in tail:
        raise OSError("Alternate data streams rejected")

    absolute = Path(os.path.abspath(raw))

    if not absolute.drive or absolute == Path(absolute.anchor):
        raise OSError("Invalid private storage path")

    if win32file.GetDriveType(absolute.anchor) != win32con.DRIVE_FIXED:
        raise OSError("Private storage requires a local fixed drive")

    volume = win32api.GetVolumeInformation(absolute.anchor)

    if volume[4].upper() != "NTFS":
        raise OSError("Private storage requires NTFS")

    return absolute


def reject_unsafe_path(path):
    path = require_local_ntfs(path)

    for component in (*reversed(path.parents), path):
        try:
            info = os.lstat(component)
        except FileNotFoundError:
            continue

        attributes = getattr(info, "st_file_attributes", 0)

        if (
            stat.S_ISLNK(info.st_mode)
            or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError("Reparse point or symbolic link rejected")

    return path


def verify_private_acl(path):
    path = reject_unsafe_path(path)
    info = os.lstat(path)

    if not (
        stat.S_ISDIR(info.st_mode)
        or stat.S_ISREG(info.st_mode)
    ):
        raise OSError("Unsupported filesystem object")

    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise OSError("Hard-linked file rejected")

    descriptor = win32security.GetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.OWNER_SECURITY_INFORMATION
        | win32security.DACL_SECURITY_INFORMATION,
    )

    if stat.S_ISDIR(info.st_mode):
        control, _ = descriptor.GetSecurityDescriptorControl()
        if not control & win32security.SE_DACL_PROTECTED:
            raise PermissionError("Directory DACL must be protected")

    owner = descriptor.GetSecurityDescriptorOwner()
    allowed = {
        win32security.ConvertSidToStringSid(sid)
        for sid in trusted_sids()
    }

    if win32security.ConvertSidToStringSid(owner) not in allowed:
        raise PermissionError("Untrusted filesystem owner")

    dacl = descriptor.GetSecurityDescriptorDacl()

    if dacl is None or dacl.GetAceCount() == 0:
        raise PermissionError("Missing or empty DACL")

    observed = set()

    for index in range(dacl.GetAceCount()):
        header, mask, sid = dacl.GetAce(index)
        ace_type, flags = header

        if ace_type != win32security.ACCESS_ALLOWED_ACE_TYPE:
            raise PermissionError("Unexpected ACL entry")

        identity = win32security.ConvertSidToStringSid(sid)

        if identity not in allowed:
            raise PermissionError("Untrusted ACL principal")

        if flags & win32con.INHERIT_ONLY_ACE:
            raise PermissionError("Inherit-only ACL rejected")

        if mask & ntsecuritycon.FILE_ALL_ACCESS != ntsecuritycon.FILE_ALL_ACCESS:
            raise PermissionError("Insufficient private access")

        if stat.S_ISDIR(info.st_mode):
            required = (
                win32con.OBJECT_INHERIT_ACE
                | win32con.CONTAINER_INHERIT_ACE
            )
            if flags & required != required:
                raise PermissionError("Missing ACL inheritance")

        observed.add(identity)

    if observed != allowed:
        raise PermissionError("Required ACL principals missing")

    return path


def create_private_directory(path):
    """Create a new dedicated directory with a protected DACL."""

    path = reject_unsafe_path(path)

    if path.exists():
        raise FileExistsError(str(path))

    if not path.parent.is_dir():
        raise OSError("Parent directory must already exist")

    dacl = win32security.ACL()

    inheritance = (
        win32con.OBJECT_INHERIT_ACE
        | win32con.CONTAINER_INHERIT_ACE
    )

    for sid in trusted_sids():
        dacl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION,
            inheritance,
            ntsecuritycon.FILE_ALL_ACCESS,
            sid,
        )

    descriptor = win32security.SECURITY_DESCRIPTOR()
    # Elevated Windows tokens may default to the Administrators group.
    # Explicitly assign the runtime user as owner without broadening the DACL.
    descriptor.SetSecurityDescriptorOwner(current_user_sid(), False)
    descriptor.SetSecurityDescriptorDacl(True, dacl, False)
    descriptor.SetSecurityDescriptorControl(
        win32security.SE_DACL_PROTECTED,
        win32security.SE_DACL_PROTECTED,
    )

    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor

    win32file.CreateDirectory(str(path), attributes)

    return verify_private_acl(path)


def verify_sqlite_files(database_path):
    """Validate the database directory and existing SQLite files."""

    database = reject_unsafe_path(database_path)

    verify_private_acl(database.parent)

    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(database) + suffix)

        try:
            os.lstat(candidate)
        except FileNotFoundError:
            continue

        if not stat.S_ISREG(os.lstat(candidate).st_mode):
            raise OSError("SQLite path is not a regular file")

        verify_private_acl(candidate)

    return database


def prepare_private_database(database_path):
    """Prepare a database inside a dedicated private NTFS directory."""
    database = reject_unsafe_path(database_path)
    parent = database.parent

    if parent == Path(parent.anchor):
        raise OSError("Database requires a dedicated private directory")

    if not parent.exists():
        create_private_directory(parent)

    verify_private_acl(parent)
    verify_sqlite_files(database)

    if not database.exists():
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR
        flags |= getattr(os, "O_BINARY", 0)
        descriptor = os.open(str(database), flags, 0o600)
        os.close(descriptor)

    verify_sqlite_files(database)
    return database
