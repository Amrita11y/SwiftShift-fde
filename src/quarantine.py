"""Persist rejected records without importing accepted rows."""
import sqlite3
from collections import Counter
from contextlib import closing

from src.check_data import inspect_feeds
from src.database import DATABASE, connect, initialize
from src.generate_data import DATA
from src.validation import Result


def save_rejection(db: sqlite3.Connection, item: Result, conflict_reason=None):
    """Use the caller's transaction. Validation errors take precedence."""
    reason = item.reason if item.reason is not None else conflict_reason
    if not reason or not reason.strip():
        raise ValueError("A rejection requires a reason")
    cursor = db.execute(
        """INSERT INTO quarantine(source, record_id, raw_payload, reason)
           VALUES (?, ?, ?, ?) ON CONFLICT(source, raw_payload) DO NOTHING""",
        (item.source, item.record_id, item.raw_payload, reason),
    )
    return "quarantined" if cursor.rowcount else "already_quarantined"


def quarantine_invalid(folder=DATA, path=DATABASE):
    """Read all feeds before writing so a broken file cannot leave a partial batch."""
    rejected = [item for _, items in inspect_feeds(folder)
                for item in items if item.reason is not None]
    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return Counter(save_rejection(db, item) for item in rejected)


if __name__ == "__main__":
    counts = quarantine_invalid()
    print(f"New: {counts['quarantined']} | Already stored: {counts['already_quarantined']}")
