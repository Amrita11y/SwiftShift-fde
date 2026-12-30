"""Import one complete three-feed batch atomically."""
import sqlite3
from collections import Counter
from contextlib import closing

from src.check_data import inspect_feeds
from src.database import DATABASE, connect, ensure_schema, initialize
from src.generate_data import DATA
from src.quarantine import save_rejection
from src.validation import IDS

# An ERP status may only move to a later stage, so no older export can undo a newer one.
STAGE = {"Pending": 0, "Confirmed": 1, "Shipped": 2, "PickedUp": 3, "InTransit": 4,
         "Delayed": 5, "OutForDelivery": 6, "Delivered": 7, "Cancelled": 7}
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
        if changed == ["order_status"]:
            before, now = STAGE[previous["order_status"]], STAGE[row["order_status"]]
            if now < before:
                return "outdated"
            if now > before:
                db.execute("UPDATE orders SET order_status = ?, raw_payload = ? WHERE order_id = ?",
                           (row["order_status"], row["raw_payload"], item.record_id))
                return "updated"
        reason = f"{key}: conflicting {item.record_id} differs in {', '.join(changed)}"

    return save_rejection(db, item, reason)


def load_feed(db, source, items):
    outcomes = [store(db, item) for item in items]
    # A clean copy corrects earlier format errors, unless the bad row is still in this file.
    clean = {item.record_id for item, outcome in zip(items, outcomes)
             if outcome not in ("quarantined", "already_quarantined")}
    present = {item.raw_payload for item in items if item.reason}
    conflict = f"{IDS[source]}: conflicting "
    for number, record_id, raw, reason in db.execute(
            "SELECT quarantine_id, record_id, raw_payload, reason FROM quarantine WHERE source = ?",
            (source,)).fetchall():
        if record_id in clean and raw not in present and not reason.startswith(conflict):
            db.execute("INSERT OR IGNORE INTO quarantine_resolutions(quarantine_id) VALUES (?)", (number,))
    return Counter(outcomes)


def ingest(folder=DATA, path=DATABASE):
    feeds = list(inspect_feeds(folder))
    with closing(connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        # Tables and records commit together, so nobody sees a half-loaded database.
        ensure_schema(db)
        return {source: load_feed(db, source, items) for source, items in feeds}


def prepare(path=DATABASE):
    """Load the feeds on first use, otherwise only check or upgrade the tables.

    Simultaneous first visits wait for each other and later ones find duplicates.
    """
    with closing(connect(path)) as db:
        new = db.execute("PRAGMA user_version").fetchone()[0] == 0
    if new:
        ingest(path=path)
    else:
        initialize(path)


if __name__ == "__main__":
    try:
        results = ingest()
    except (OSError, ValueError) as error:
        raise SystemExit(f"Import stopped and nothing was saved. {error}") from None
    for source, counts in results.items():
        print(source, counts.total(), dict(counts))
