"""Back up and migrate tenant SQLite graph snapshots to PostgreSQL.

Dry-run is the default. A real migration requires the explicit --apply flag.
All tenant snapshots are written in one PostgreSQL transaction.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import stat
import sqlite3
import sys
import tempfile

from iskra.storage.sqlite import SQLiteGraphStore
from iskra.storage.private_path import (
    experimental_windows_acl_enabled,
    require_private_storage_platform,
)



class MigrationError(RuntimeError):
    pass


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_private_backup(source_path, backup_dir):
    """Create a consistent SQLite backup using SQLite's online backup API."""
    source = os.path.abspath(source_path)
    if not os.path.isfile(source):
        raise FileNotFoundError("Źródłowa baza tenantów nie istnieje")
    destination_dir = os.path.abspath(backup_dir)
    if experimental_windows_acl_enabled():
        from iskra.storage.windows_acl import (
            create_private_directory,
            verify_private_acl,
            verify_sqlite_files,
        )
        verify_sqlite_files(source)
        if not os.path.exists(destination_dir):
            create_private_directory(destination_dir)
        verify_private_acl(destination_dir)
    else:
        require_private_storage_platform()
        os.makedirs(destination_dir, mode=0o700, exist_ok=True)
        os.chmod(destination_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = os.path.join(
        destination_dir,
        f"iskra-tenant-snapshot-{stamp}-{secrets.token_hex(4)}.sqlite3",
    )
    descriptor = os.open(
        backup_path,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
        0o600,
    )
    os.close(descriptor)
    try:
        if experimental_windows_acl_enabled():
            verify_sqlite_files(backup_path)
        with closing(sqlite3.connect(source)) as source_db:
            with closing(sqlite3.connect(backup_path)) as backup_db:
                source_db.backup(backup_db)
        if experimental_windows_acl_enabled():
            verify_sqlite_files(backup_path)
        else:
            os.chmod(backup_path, 0o600)
        return backup_path
    except Exception:
        try:
            os.unlink(backup_path)
        except OSError:
            pass
        raise


def _validate_migration_graph(graph):
    """Reject lossy or malformed source data; migration must never clamp or deduplicate."""
    if not isinstance(graph, dict):
        raise MigrationError("Źródłowy graf nie jest obiektem")
    neurons = graph.get("neurons")
    synapses = graph.get("synapses")
    if not isinstance(neurons, dict) or not isinstance(synapses, list):
        raise MigrationError("Źródłowy graf nie zawiera poprawnych neurons i synapses")

    clean_neurons = {}
    for node_id, node in neurons.items():
        if not isinstance(node_id, str) or not node_id.strip() or len(node_id) > 160:
            raise MigrationError("Źródłowy graf zawiera nieprawidłowy node_id")
        if not isinstance(node, dict):
            raise MigrationError(f"Nieprawidłowy węzeł źródłowy: {node_id}")
        label = node.get("label")
        if not isinstance(label, str) or len(label) > 500:
            raise MigrationError(f"Nieprawidłowa etykieta węzła: {node_id}")
        try:
            weight = float(node.get("weight"))
            created = float(node.get("created"))
        except (TypeError, ValueError, OverflowError):
            raise MigrationError(f"Nieprawidłowe dane liczbowe węzła: {node_id}") from None
        if not (0.0 <= weight <= 1.0) or not math.isfinite(weight):
            raise MigrationError(f"Waga poza zakresem węzła: {node_id}")
        if not math.isfinite(created):
            raise MigrationError(f"Nieprawidłowy czas węzła: {node_id}")
        clean_neurons[node_id] = {"label": label, "weight": weight, "created": created}

    clean_synapses = []
    seen_edges = set()
    for edge in synapses:
        if not isinstance(edge, dict):
            raise MigrationError("Nieprawidłowa synapsa źródłowa")
        source, target = edge.get("from"), edge.get("to")
        if (not isinstance(source, str) or not isinstance(target, str)
                or source not in clean_neurons or target not in clean_neurons):
            raise MigrationError("Synapsa źródłowa wskazuje nieistniejący węzeł")
        key = (source, target)
        if key in seen_edges:
            raise MigrationError("Źródłowy graf zawiera zduplikowaną synapsę")
        seen_edges.add(key)
        try:
            strength = float(edge.get("strength"))
        except (TypeError, ValueError, OverflowError):
            raise MigrationError("Nieprawidłowa siła synapsy") from None
        if not (0.0 <= strength <= 1.0) or not math.isfinite(strength):
            raise MigrationError("Siła synapsy poza dozwolonym zakresem")
        clean_synapses.append({"from": source, "to": target, "strength": strength})

    return {"neurons": clean_neurons, "synapses": clean_synapses}


def verify_private_backup(backup_path, expected_sha256):
    """Verify checksum, SQLite integrity, foreign keys and tenant graph schema."""
    path = os.path.abspath(backup_path)
    if os.path.islink(path) or not os.path.isfile(path):
        raise MigrationError("Kopia musi być istniejącym zwykłym plikiem")
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise MigrationError("Wymagana jest poprawna suma SHA-256 kopii")
    actual = sha256_file(path)
    if not hmac.compare_digest(actual, expected_sha256.lower()):
        raise MigrationError("Suma SHA-256 kopii nie zgadza się")
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise MigrationError("Kontrola integralności kopii SQLite nie powiodła się")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise MigrationError("Kopia SQLite zawiera naruszenia kluczy obcych")
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if not {"graph_neurons", "graph_synapses"}.issubset(tables):
                raise MigrationError("Kopia nie zawiera schematu grafu tenantów")
    except sqlite3.DatabaseError as exc:
        raise MigrationError("Plik kopii nie jest poprawną bazą SQLite") from exc
    return {"path": path, "sha256": actual, "integrity": "ok"}


def restore_private_backup(backup_path, target_path, expected_sha256):
    """Restore a checksum-verified snapshot from one opened inode to a NEW path."""
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise MigrationError("Wymagana jest poprawna suma SHA-256 kopii")
    target = os.path.abspath(target_path)
    source = os.path.abspath(backup_path)
    if target == source:
        raise MigrationError("Ścieżka docelowa nie może wskazywać pliku kopii")
    directory = os.path.dirname(target)
    windows_acl = experimental_windows_acl_enabled()

    if windows_acl:
        from iskra.storage.windows_acl import (
            create_private_directory,
            verify_private_acl,
            verify_sqlite_files,
            reject_unsafe_path,
        )
        try:
            reject_unsafe_path(source)
            reject_unsafe_path(target)
            verify_sqlite_files(source)
            if not os.path.exists(directory):
                create_private_directory(directory)
            verify_private_acl(directory)
        except OSError as exc:
            raise MigrationError("Windows restore ACL validation failed") from exc
    else:
        require_private_storage_platform()
        os.makedirs(directory, mode=0o700, exist_ok=True)

    # Open once without following symlinks. Hash, validate and publish the same
    # private staged bytes; do not verify one pathname and later reopen it.
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        source_fd = os.open(source, flags)
    except OSError as exc:
        raise MigrationError("Kopia musi być istniejącym zwykłym plikiem") from exc

    descriptor, temporary = tempfile.mkstemp(prefix=".iskra-restore-", dir=directory)
    digest = hashlib.sha256()
    try:
        with os.fdopen(source_fd, "rb") as input_file, os.fdopen(descriptor, "wb") as output:
            if not os.path.isfile(source) or not stat.S_ISREG(os.fstat(input_file.fileno()).st_mode):
                raise MigrationError("Kopia musi być istniejącym zwykłym plikiem")
            for chunk in iter(lambda: input_file.read(1024 * 1024), b""):
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())

        actual = digest.hexdigest()
        if not hmac.compare_digest(actual, expected_sha256.lower()):
            raise MigrationError("Suma SHA-256 kopii nie zgadza się")

        try:
            with closing(sqlite3.connect(f"file:{temporary}?mode=ro", uri=True)) as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise MigrationError("Kontrola integralności kopii SQLite nie powiodła się")
                if connection.execute("PRAGMA foreign_key_check").fetchall():
                    raise MigrationError("Kopia SQLite zawiera naruszenia kluczy obcych")
                tables = {
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                if not {"graph_neurons", "graph_synapses"}.issubset(tables):
                    raise MigrationError("Kopia nie zawiera schematu grafu tenantów")
        except sqlite3.DatabaseError as exc:
            raise MigrationError("Plik kopii nie jest poprawną bazą SQLite") from exc

        if windows_acl:
            import win32file
            import win32con

            verify_sqlite_files(temporary)
            reject_unsafe_path(target)

            if os.path.lexists(target):
                raise FileExistsError(target)

            # Same-volume move, without replacement permission.
            win32file.MoveFileEx(
                temporary,
                target,
                getattr(win32con, "MOVEFILE_WRITE_THROUGH", 0x00000008),
            )
            verify_sqlite_files(target)
        else:
            os.chmod(temporary, 0o600)
            os.link(temporary, target)
            os.unlink(temporary)
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except FileExistsError:
        raise MigrationError("Plik docelowy już istnieje; odtwarzanie przerwane bez nadpisania") from None
    finally:
        # Also clean up on the existing-target path; the published target is
        # a separate hard link and remains intact after this unlink.
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        except OSError:
            pass
    return {
        "restored_path": target,
        "sha256": actual,
        "bytes": os.path.getsize(target),
        "status": "restored_verified",
    }


def read_tenant_snapshots(sqlite_path):
    """Read and validate all tenant snapshots from a consistent SQLite copy."""
    with closing(sqlite3.connect(sqlite_path)) as connection:
        connection.row_factory = sqlite3.Row
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise MigrationError("Kontrola integralności SQLite nie powiodła się")
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise MigrationError("Źródłowa baza zawiera naruszenia kluczy obcych")
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"graph_neurons", "graph_synapses"}.issubset(tables):
            raise MigrationError("Źródłowa baza nie zawiera schematu grafu tenantów")

        tenant_rows = connection.execute(
            """
            SELECT tenant_id FROM graph_neurons
            UNION
            SELECT tenant_id FROM graph_synapses
            ORDER BY tenant_id
            """
        ).fetchall()
        snapshots = {}
        for tenant_row in tenant_rows:
            tenant_id = tenant_row["tenant_id"]
            if not isinstance(tenant_id, str) or not tenant_id.strip() or tenant_id == "system":
                raise MigrationError("Źródłowa baza zawiera niedozwolony tenant_id")
            neurons = connection.execute(
                """
                SELECT node_id, label, weight, created
                FROM graph_neurons WHERE tenant_id = ? ORDER BY node_id
                """,
                (tenant_id,),
            ).fetchall()
            synapses = connection.execute(
                """
                SELECT source_id, target_id, strength
                FROM graph_synapses WHERE tenant_id = ?
                ORDER BY source_id, target_id
                """,
                (tenant_id,),
            ).fetchall()
            graph = {
                "neurons": {
                    row["node_id"]: {
                        "label": row["label"],
                        "weight": row["weight"],
                        "created": row["created"],
                    }
                    for row in neurons
                },
                "synapses": [
                    {
                        "from": row["source_id"],
                        "to": row["target_id"],
                        "strength": row["strength"],
                    }
                    for row in synapses
                ],
            }
            snapshots[tenant_id] = _validate_migration_graph(graph)
    return snapshots


def _read_postgres_snapshot(cursor, tenant_id):
    cursor.execute(
        """
        SELECT node_id, label, weight, created
        FROM iskra_graph_neurons WHERE tenant_id = %s ORDER BY node_id
        """,
        (tenant_id,),
    )
    neurons = cursor.fetchall()
    cursor.execute(
        """
        SELECT source_id, target_id, strength
        FROM iskra_graph_synapses WHERE tenant_id = %s
        ORDER BY source_id, target_id
        """,
        (tenant_id,),
    )
    synapses = cursor.fetchall()
    return {
        "neurons": {
            row[0]: {"label": row[1], "weight": row[2], "created": row[3]}
            for row in neurons
        },
        "synapses": [
            {"from": row[0], "to": row[1], "strength": row[2]}
            for row in synapses
        ],
    }


def migrate_snapshots(sqlite_path, postgres_dsn=None, apply=False,
                      replace_existing=False, connect_factory=None):
    """Dry-run by default; commit every tenant together or roll back all."""
    snapshots = read_tenant_snapshots(sqlite_path)
    report = {
        "dry_run": not apply,
        "tenant_count": len(snapshots),
        "tenants": [
            {
                "tenant_id": tenant_id,
                "neurons": len(graph["neurons"]),
                "synapses": len(graph["synapses"]),
            }
            for tenant_id, graph in sorted(snapshots.items())
        ],
        "replace_existing": bool(replace_existing),
    }
    if not apply:
        if replace_existing:
            raise ValueError("--replace-existing wymaga --apply")
        return report
    if not isinstance(postgres_dsn, str) or not postgres_dsn.strip():
        raise ValueError("Brak docelowego PostgreSQL DSN")

    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Zainstaluj psycopg[binary], aby migrować do PostgreSQL") from exc
    connect = connect_factory or psycopg.connect

    try:
        with connect(postgres_dsn) as connection:
            with connection.cursor() as cursor:
                for tenant_id, graph in sorted(snapshots.items()):
                    cursor.execute(
                        "SELECT set_config('iskra.tenant_id', %s, true)",
                        (tenant_id,),
                    )
                    cursor.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM iskra_graph_neurons
                            WHERE tenant_id = %s
                        )
                        """,
                        (tenant_id,),
                    )
                    exists = cursor.fetchone()[0]
                    if exists and not replace_existing:
                        raise MigrationError(
                            f"Tenant {tenant_id} już ma dane w PostgreSQL; wymagane jawne --replace-existing"
                        )
                    if exists:
                        cursor.execute(
                            "DELETE FROM iskra_graph_synapses WHERE tenant_id = %s",
                            (tenant_id,),
                        )
                        cursor.execute(
                            "DELETE FROM iskra_graph_neurons WHERE tenant_id = %s",
                            (tenant_id,),
                        )
                    SQLiteGraphStore._validate_graph(graph)
                    cursor.executemany(
                        """
                        INSERT INTO iskra_graph_neurons
                            (tenant_id, node_id, label, weight, created)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        [
                            (tenant_id, node_id, node["label"], node["weight"], node["created"])
                            for node_id, node in graph["neurons"].items()
                        ],
                    )
                    cursor.executemany(
                        """
                        INSERT INTO iskra_graph_synapses
                            (tenant_id, source_id, target_id, strength)
                        VALUES (%s, %s, %s, %s)
                        """,
                        [
                            (tenant_id, edge["from"], edge["to"], edge["strength"])
                            for edge in graph["synapses"]
                        ],
                    )
                    actual = _read_postgres_snapshot(cursor, tenant_id)
                    if actual != graph:
                        raise MigrationError(
                            f"Weryfikacja semantyczna nie powiodła się dla tenant {tenant_id}"
                        )
    except psycopg.Error as exc:
        raise MigrationError("Migracja PostgreSQL została wycofana z powodu błędu bazy") from exc

    report["dry_run"] = False
    report["status"] = "committed_and_verified"
    return report


def write_private_manifest(path, payload):
    destination = str(path)
    directory = os.path.dirname(os.path.abspath(destination))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".iskra-migration-", dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
        os.chmod(destination, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def resolve_postgres_dsn(cli_value=None, environ=None):
    """Resolve the migration target explicitly; never guess from DATABASE_URL."""
    if isinstance(cli_value, str) and cli_value.strip():
        return cli_value.strip()
    env = os.environ if environ is None else environ
    migration_dsn = str(env.get("ISKRA_POSTGRES_MIGRATION_DSN", "") or "").strip()
    runtime_dsn = str(env.get("ISKRA_POSTGRES_DSN", "") or "").strip()
    return migration_dsn or runtime_dsn or ""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Ścieżka do iskra_tenants.sqlite3")
    parser.add_argument("--backup-dir", required=True, help="Prywatny katalog kopii")
    parser.add_argument("--postgres-dsn", default=resolve_postgres_dsn(), help="Docelowy DSN; najpierw ISKRA_POSTGRES_MIGRATION_DSN, następnie ISKRA_POSTGRES_DSN")
    parser.add_argument("--apply", action="store_true", help="Wykonaj zapis do PostgreSQL; bez tego tylko dry-run")
    parser.add_argument("--replace-existing", action="store_true", help="Jawnie zastąp istniejące grafy tenantów")
    args = parser.parse_args(argv)

    if args.replace_existing and not args.apply:
        parser.error("--replace-existing wymaga --apply")

    backup = create_private_backup(args.source, args.backup_dir)
    report = migrate_snapshots(
        backup,
        postgres_dsn=args.postgres_dsn,
        apply=args.apply,
        replace_existing=args.replace_existing,
    )
    report["backup_path"] = backup
    report["backup_sha256"] = sha256_file(backup)
    report["created_at"] = datetime.now(timezone.utc).isoformat()
    manifest = backup + ".manifest.json"
    write_private_manifest(manifest, report)
    report["manifest_path"] = manifest
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
