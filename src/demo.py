"""Private demo copies: correct quarantined records and simulate a dirty feed.

Changes go to a temporary copy of the database. The shared database is only read.
"""
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from src.database import connect
from src.ingestion import ingest, load_feed
from src.validation import IDS, validate

FIELDS = {
    "orders": ("order_id", "shipment_id", "carrier", "customer_id", "customer_tier", "order_date",
               "promised_at", "order_value", "contracted_rate", "currency", "order_status"),
    "tracking": ("event_id", "order_id", "carrier", "status", "event_timestamp", "received_at"),
    "invoices": ("invoice_id", "order_id", "shipment_id", "carrier", "invoiced_amount", "currency",
                 "invoice_date", "refund_claim"),
}
REPLAYED = {
    "inserted": "Corrected record loaded.",
    "updated": "Order status moved forward.",
    "duplicate": "This record was already loaded, so nothing was added.",
    "outdated": "A newer status is already loaded, so nothing was changed.",
}
MAX_BATCHES = 3


class Demo:
    """One visitor's copy. Its folder is deleted on reset or when the session ends."""

    def __init__(self, source):
        self._folder = TemporaryDirectory(prefix="swiftship-demo-", ignore_cleanup_errors=True)
        self.path = Path(self._folder.name) / "demo.sqlite3"
        self.batches = 0
        self._backup(source, self.path)

    @staticmethod
    def _backup(source, target):
        with closing(connect(source, read_only=True)) as original, closing(sqlite3.connect(target)) as copy:
            original.backup(copy)

    def simulate(self):
        """Import the next batch through the normal pipeline and count the outcomes by feed."""
        if self.batches >= MAX_BATCHES:
            raise ValueError("Reset the demo before adding more batches")
        number = self.batches + 1
        results = {source: Counter() for source in FIELDS}
        # Stage both imports on the same filesystem. All SQLite handles must
        # be closed before the atomic replacement, especially on Windows.
        with TemporaryDirectory(dir=self.path.parent, ignore_cleanup_errors=True) as work:
            staged = Path(work) / "pending.sqlite3"
            self._backup(self.path, staged)
            for index, feeds in enumerate(dirty_batch(number)):
                folder = Path(work) / f"feed-{index}"
                write_feeds(folder, *feeds)
                for source, counts in ingest(folder, staged).items():
                    results[source] += counts
            staged.replace(self.path)
            self.batches = number
        return results

    def close(self):
        self._folder.cleanup()


def printable(value):
    """Damaged characters cannot be sent to a browser."""
    return "" if value is None else str(value).encode("utf-8", "replace").decode()


def editable(source, raw):
    """Return fields and extra columns. None for extras signals unreadable JSON."""
    try:
        record = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        return dict.fromkeys(FIELDS[source], ""), None
    if not isinstance(record, dict):
        record = {}
    known = {field: printable(record.get(field)) for field in FIELDS[source]}
    return known, {printable(k): printable(v) for k, v in record.items() if k not in known}


def replay(path, number, values):
    """Send a corrected record through validation and import. Returns (accepted, message).

    A rejected correction rolls back, so it leaves the database exactly as it was.
    """
    with closing(connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        held = db.execute("""SELECT source, record_id, reason, resolved_at FROM quarantine
                             LEFT JOIN quarantine_resolutions USING(quarantine_id)
                             WHERE quarantine_id = ?""", (number,)).fetchone()
        if held is None:
            return False, "This quarantined record does not exist."
        if held["resolved_at"]:
            return False, "This record is already resolved. Nothing was changed."
        source, key = held["source"], IDS[held["source"]]
        item = validate(source, {field: values.get(field, "") for field in FIELDS[source]})
        if item.reason:
            return False, item.reason
        # Only a conflict can mean the ID itself was wrong.
        if held["record_id"] not in (None, item.record_id) and not held["reason"].startswith(f"{key}: conflicting "):
            return False, f"{key}: must stay {held['record_id']}"
        outcome = next(iter(load_feed(db, source, [item])))
        if outcome not in REPLAYED:
            return False, db.execute("SELECT reason FROM quarantine WHERE source = ? AND raw_payload = ?",
                                     (source, item.raw_payload)).fetchone()[0]
        db.execute("INSERT OR IGNORE INTO quarantine_resolutions(quarantine_id) VALUES (?)", (number,))
        db.commit()
        return True, REPLAYED[outcome]


def dirty_batch(number):
    """Two deliveries with new IDs: one with bad rows, then an ERP export with a renamed column."""
    base = number * 1000
    o, s, i, e = ([f"{letter}{base + k}" for k in range(1, 5)] for letter in "OSIE")

    def order(k, carrier, tier, promised, rate, status="Delivered", order_id=None):
        return dict(zip(FIELDS["orders"], (
            o[k] if order_id is None else order_id, s[k], carrier, f"C{base + k + 1}", tier,
            "2026-11-20T09:00:00Z", promised, "400.00", rate, "USD", status)))

    def scan(event_id, order_id, carrier, status, when):
        return dict(zip(FIELDS["tracking"], (event_id, order_id, carrier, status, when, "2026-11-28T12:00:00Z")))

    def bill(invoice_id, k, carrier, amount):
        return dict(zip(FIELDS["invoices"], (
            invoice_id, o[k], s[k], carrier, amount, "USD", "2026-11-28", "0.00")))

    late = scan(e[0] + "-2", o[0], "OakExpress", "Delivered", "2026-11-26T15:00:00Z")
    normal = bill(i[1], 1, "LakeFreight", "40.00")
    first = (
        [order(0, "OakExpress", "Enterprise", "2026-11-26T09:00:00Z", "60.00"),
         order(1, "LakeFreight", "Standard", "2026-11-27T09:00:00Z", "40.00"),
         order(3, "PineParcel", "Standard", "2026-12-03T09:00:00Z", "35.00", "InTransit", order_id="")],
        [scan(e[0] + "-1", o[0], "OakExpress", "PickedUp", "2026-11-24T09:00:00Z"), late, late,
         scan(e[1] + "-1", o[1], "LakeFreight", "Delivered", "2026-11-26T10:00:00Z"),
         scan(e[1] + "-2", o[1], "LakeFreight", "PickedUp", "2026-11-31T25:61:00Z"),
         scan(e[3] + "-1", "", "PineParcel", "InTransit", "2026-11-25T10:00:00Z")],
        # The third row is an exact repeat. The fourth bills the same shipment again.
        [bill(i[0], 0, "OakExpress", "75.00"), normal, normal, bill(i[3], 1, "LakeFreight", "40.00"),
         bill(i[2], 2, "PineParcel", "55.00")],
    )
    renamed = [{"promise_date" if k == "promised_at" else k: v for k, v in row.items()} for row in (
        order(2, "PineParcel", "Standard", "2026-12-03T09:00:00Z", "55.00", "InTransit"),)]
    return first, (renamed, [], [])


def write_feeds(folder, orders, tracking, invoices):
    folder.mkdir()
    for source, rows in (("orders", orders), ("invoices", invoices)):
        with (folder / f"{source}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, rows[0] if rows else FIELDS[source])
            writer.writeheader()
            writer.writerows(rows)
    (folder / "tracking.json").write_text(json.dumps(tracking), encoding="utf-8")
