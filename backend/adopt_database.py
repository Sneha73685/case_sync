"""
Adopt an existing, unmanaged CaseSync SQLite database into Alembic.

An existing database has the application tables but no ``alembic_version``
table. It may be stamped at ``0001_baseline`` only after it has been shown
to have exactly the baseline schema. This tool does the verification and the
stamp in one invocation, so the stamp cannot happen without the checks.
See migrations/README.md, "Existing installations".

    python adopt_database.py verify  <database file>
    python adopt_database.py stamp   <database file> --expect-sha256 <hex> --backup <backup file>
    python adopt_database.py upgrade <database file>

The database is always named explicitly; this tool never takes it from the
application settings. Only schema metadata and aggregate check results are
read and printed, never rows. Nothing here runs at application startup.
"""

import argparse
import hashlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Dict, List

from alembic import command
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parent
BASELINE = "0001_baseline"
VERSION_TABLE = "alembic_version"


class AdoptionError(RuntimeError):
    """A check failed. Nothing was changed by the step that raised it."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _alembic_config(path: Path) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    return cfg


def schema_snapshot(path: Path) -> Dict:
    """Schema metadata only (no rows), excluding Alembic's version table."""
    con = _read_only(path)
    try:
        master = {
            (kind, name): ddl
            for kind, name, table, ddl in con.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master")
            if table != VERSION_TABLE
        }
        tables = {}
        for kind, name in sorted(master):
            if kind != "table":
                continue
            indexes = sorted(tuple(row[1:]) for row in con.execute(f"PRAGMA index_list('{name}')"))
            tables[name] = {
                "columns": [tuple(row) for row in con.execute(f"PRAGMA table_info('{name}')")],
                "foreign keys": sorted(tuple(row) for row in con.execute(f"PRAGMA foreign_key_list('{name}')")),
                "indexes": indexes,
                "index columns": {
                    index[0]: [tuple(row) for row in con.execute(f"PRAGMA index_info('{index[0]}')")]
                    for index in indexes
                },
            }
        return {"objects": master, "tables": tables}
    finally:
        con.close()


def schema_differences(actual: Dict, expected: Dict) -> List[str]:
    """Schema-level differences, described without any data."""
    found = []
    for key in sorted(set(actual["objects"]) | set(expected["objects"])):
        label = f"{key[0]} {key[1]}"
        if key not in expected["objects"]:
            found.append(f"unexpected {label}")
        elif key not in actual["objects"]:
            found.append(f"missing {label}")
        elif actual["objects"][key] != expected["objects"][key]:
            found.append(f"definition of {label} differs")
    for table in sorted(set(actual["tables"]) & set(expected["tables"])):
        for part, value in expected["tables"][table].items():
            if actual["tables"][table][part] != value:
                found.append(f"table {table}: {part} differ")
    return found


def integrity_problems(path: Path) -> List[str]:
    """Integrity and foreign-key results. Counts only, never row values."""
    con = _read_only(path)
    try:
        problems = []
        if [row[0] for row in con.execute("PRAGMA integrity_check")] != ["ok"]:
            problems.append("integrity_check did not return ok")
        violations = len(con.execute("PRAGMA foreign_key_check").fetchall())
        if violations:
            problems.append(f"foreign_key_check found {violations} violation(s)")
        return problems
    finally:
        con.close()


def current_revision(path: Path):
    con = _read_only(path)
    try:
        present = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?", (VERSION_TABLE,)
        ).fetchone()[0]
        if not present:
            return None
        return [row[0] for row in con.execute(f"SELECT version_num FROM {VERSION_TABLE}")]
    finally:
        con.close()


def reference_snapshot(revision: str) -> Dict:
    """Schema that the migrations create up to ``revision``, built in a temp dir."""
    with tempfile.TemporaryDirectory(prefix="casesync-reference-") as folder:
        reference = Path(folder) / "reference.db"
        command.upgrade(_alembic_config(reference), revision)
        return schema_snapshot(reference)


def baseline_problems(path: Path) -> List[str]:
    """Everything that stops ``path`` from being stamped at the baseline."""
    if not path.is_file():
        return ["database file does not exist"]
    for suffix in ("-wal", "-shm", "-journal"):
        if Path(str(path) + suffix).exists():
            return [f"a {suffix} file exists: the database is in use or was not closed cleanly"]
    if current_revision(path) is not None:
        return ["database already has an alembic_version table"]
    return integrity_problems(path) + schema_differences(
        schema_snapshot(path), reference_snapshot(BASELINE))


def _stop_if(problems: List[str], what: str) -> None:
    if problems:
        raise AdoptionError(f"{what}:\n" + "\n".join(f"  - {problem}" for problem in problems))


def verify(path: Path) -> None:
    _stop_if(baseline_problems(path), "Not adoptable")


def stamp(path: Path, expect_sha256: str, backup: Path) -> None:
    """
    Stamp ``path`` at the baseline, only if: it is the exact file that was
    reviewed (checksum), a sound backup with the baseline schema exists, and
    the database itself verifies against the baseline right now.
    """
    if not path.is_file():
        raise AdoptionError("database file does not exist")
    if sha256(path) != expect_sha256.lower():
        raise AdoptionError("database checksum differs from the reviewed one; repeat the preparation")
    if not backup.is_file() or backup.stat().st_size == 0:
        raise AdoptionError("backup file is missing or empty")
    if backup.resolve() == path.resolve():
        raise AdoptionError("backup and database are the same file")
    _stop_if(baseline_problems(backup), "Backup is not a sound baseline database")
    _stop_if(baseline_problems(path), "Not adoptable")

    before = schema_snapshot(path)
    cfg = _alembic_config(path)
    # Set only here, after every check above has passed. migrations/env.py
    # refuses to stamp an unmanaged database without it.
    cfg.attributes["baseline_verified"] = True
    command.stamp(cfg, BASELINE)

    problems = integrity_problems(path) + schema_differences(schema_snapshot(path), before)
    if current_revision(path) != [BASELINE]:
        problems.append("alembic_version does not report the baseline")
    _stop_if(problems, "Stamped, but post-stamp verification failed")


def upgrade(path: Path) -> None:
    """Upgrade an already managed database to head and verify the result."""
    if not path.is_file():
        raise AdoptionError("database file does not exist")
    if current_revision(path) is None:
        raise AdoptionError("database is not managed by Alembic; verify and stamp it first")
    _stop_if(integrity_problems(path), "Not upgraded")

    command.upgrade(_alembic_config(path), "head")

    problems = integrity_problems(path) + schema_differences(
        schema_snapshot(path), reference_snapshot("head"))
    _stop_if(problems, "Upgraded, but post-upgrade verification failed")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("verify", "stamp", "upgrade"):
        action = actions.add_parser(name)
        action.add_argument("database", type=Path)
        if name == "stamp":
            action.add_argument("--expect-sha256", required=True)
            action.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args(argv)
    path = args.database.expanduser().resolve()

    try:
        if args.action == "verify":
            verify(path)
            print("OK: schema is exactly 0001_baseline; integrity and foreign keys are sound.")
        elif args.action == "stamp":
            stamp(path, args.expect_sha256, args.backup.expanduser().resolve())
            print("OK: stamped at 0001_baseline; no other schema object changed.")
        else:
            upgrade(path)
            print(f"OK: at revision {current_revision(path)[0]}; schema matches the migrations.")
    except AdoptionError as error:
        print(f"STOPPED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
