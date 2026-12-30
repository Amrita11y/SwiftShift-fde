"""Inspect the seed feeds without loading them into SQLite."""
import csv
import json

from src.generate_data import DATA
from src.validation import validate


def inspect_feeds(folder=DATA):
    for source, suffix in (("orders", "csv"), ("tracking", "json"), ("invoices", "csv")):
        with (folder / f"{source}.{suffix}").open(encoding="utf-8", newline="") as stream:
            if suffix == "json":
                records = json.load(stream)
            else:
                records = csv.DictReader(stream, strict=True)
                fields = records.fieldnames
                if not fields or not all(fields) or len(set(fields)) != len(fields):
                    raise ValueError(f"{source}: missing or duplicate CSV headers")
            if suffix == "json" and not isinstance(records, list):
                raise ValueError("tracking: expected a JSON array")
            yield source, [validate(source, record) for record in records]


if __name__ == "__main__":
    for source, results in inspect_feeds():
        failures = [item for item in results if item.reason]
        print(f"{source}: {len(results) - len(failures)}/{len(results)} valid before deduplication")
        for item in failures:
            print(f"  {item.record_id}: {item.reason}")
