"""Import one complete three-feed batch atomically."""
import sqlite3
from collections import Counter
from contextlib import closing

from src.check_data import inspect_feeds
from src.database import DATABASE, initialize
from src.generate_data import DATA
from src.quarantine import save_rejection
from src.validation import IDS

TABLES = {"orders": "orders", "tracking": "tracking_events", "invoices": "invoices"}


def store(db, item):
    reason = item.reason
    if not reason:
        table, key = TABLES[item.source], IDS[item.source]
        # Column names come exclusively from the validator's normalized schema.
        row = item.row
        previous = db.execute(
            f"SELECT * FROM {table} WHERE {key} = ?", (item.record_id,)
        ).fetchone()
        if previous is None:
            columns = ", ".join(row)
            params = ", ".join("?" for _ in row)
            db.execute(f"INSERT INTO {table} ({columns}) VALUES ({params})", tuple(row.values()))
            return "inserted"
        changed = [k for k in row if k != "raw_payload" and previous[k] != row[k]]
        if not changed:
            return "duplicate"
        reason = f"{key}: conflicting {item.record_id} differs in {', '.join(changed)}"

    return save_rejection(db, item, reason)


def ingest(folder=DATA, path=DATABASE):
    feeds = list(inspect_feeds(folder))
    initialize(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        return {source: Counter(store(db, item) for item in items)
                for source, items in feeds}


if __name__ == "__main__":
    for source, counts in ingest().items():
        print(source, counts.total(), dict(counts))
