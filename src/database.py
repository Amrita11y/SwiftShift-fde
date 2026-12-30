"""Initialize an empty SQLite database without importing source feeds."""
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
DATABASE = SCHEMA.parents[1] / "data" / "swiftship.sqlite3"
VERSION = 2
UPGRADE_MARK = "-- Version 2."


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Wait for another process that is creating or loading the same file.
    return sqlite3.connect(path, timeout=30)


def run(db, script):
    """Execute statements one by one. executescript would commit the open transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""


def ensure_schema(db):
    """Create or upgrade tables inside the caller's write transaction."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    script = SCHEMA.read_text(encoding="utf-8")
    if version == 0:
        if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
            raise ValueError("Refusing to initialize a nonempty unversioned database")
        run(db, script)
    elif version == 1:
        # Adds the new table only. Existing rows are untouched.
        run(db, "--" + script.partition(UPGRADE_MARK)[2])
    elif version != VERSION:
        raise ValueError(f"Unsupported schema version {version}")
    if version != VERSION:
        db.execute(f"PRAGMA user_version = {VERSION}")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    missing = {"orders", "tracking_events", "invoices", "quarantine", "quarantine_resolutions"} - tables
    if missing:
        raise ValueError(f"Missing tables: {sorted(missing)}")
    if [tuple(row) for row in db.execute("PRAGMA integrity_check")] != [("ok",)]:
        raise RuntimeError("SQLite integrity check failed")


def initialize(path=DATABASE):
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ensure_schema(db)


if __name__ == "__main__":
    initialize()
    print(f"Schema v{VERSION} ready at {DATABASE}")
