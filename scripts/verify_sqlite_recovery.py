"""Create a SQLite snapshot and rehearse recovery without replacing a live database."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile


def readonly(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)


def snapshot(source, destination):
    if destination.exists():
        raise FileExistsError("Destination already exists.")
    with closing(readonly(source)) as src, closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)


def verify(path):
    with closing(readonly(path)) as con:
        if con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite integrity check failed.")
        schema = con.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        counts = {}
        for kind, name, _, _ in schema:
            if kind == "table":
                quoted = '"' + name.replace('"', '""') + '"'
                counts[name] = con.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
        if not counts:
            raise RuntimeError("No application tables found.")
        return schema, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True,
                        help="Existing HR-authorized restricted backup directory outside repository")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    destination = args.destination.resolve(strict=True)
    repo = Path(__file__).resolve().parents[1]
    if not source.is_file() or not destination.is_dir():
        parser.error("Source must be a file and destination an existing directory.")
    if destination == repo or repo in destination.parents:
        parser.error("Do not store employee backups in the Git repository.")
    folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("recovery-%Y%m%d-%H%M%S-"),
                                   dir=destination))
    backup = folder / "backup.sqlite3"
    restored = folder / "restored-test.sqlite3"
    snapshot(source, backup)
    expected = verify(backup)
    snapshot(backup, restored)
    if verify(restored) != expected:
        raise RuntimeError("Restored schema or table counts differ from backup.")
    print("PASS: SQLite backup integrity, isolated restore integrity, schema and table counts.")
    print("Live database not replaced. Retain or dispose of test copy under HR policy.")
    print("Full application recovery still requires configuration, assets and isolated startup testing.")
    print("Recovery folder:", folder)


if __name__ == "__main__":
    main()
