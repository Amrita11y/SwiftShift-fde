"""Initialize an empty SQLite database without importing source feeds."""
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
DATABASE = SCHEMA.parents[1] / "data" / "swiftship.sqlite3"
VERSION = 1


def initialize(path=DATABASE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("Refusing to initialize a nonempty unversioned database")
            with db:
                db.executescript(
                    "BEGIN IMMEDIATE;\n" + SCHEMA.read_text(encoding="utf-8")
                    + f"\nPRAGMA user_version = {VERSION};\nCOMMIT;"
                )
        elif version != VERSION:
            raise ValueError(f"Unsupported schema version {version}")
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )}
        missing = {"orders", "tracking_events", "invoices", "quarantine"} - tables
        if missing:
            raise ValueError(f"Missing tables: {sorted(missing)}")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite integrity check failed")


if __name__ == "__main__":
    initialize()
    print(f"Schema v{VERSION} ready at {DATABASE}")
