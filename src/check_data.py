"""Inspect the seed feeds without loading them into SQLite."""
from src.generate_data import DATA
from src.read_feeds import read_feed
from src.validation import Result, validate


def inspect_feeds(folder=DATA):
    for source, suffix in (("orders", "csv"), ("tracking", "json"), ("invoices", "csv")):
        yield source, [item if isinstance(item, Result) else validate(source, item)
                       for item in read_feed(source, folder / f"{source}.{suffix}")]


if __name__ == "__main__":
    for source, results in inspect_feeds():
        failures = [item for item in results if item.reason]
        print(f"{source}: {len(results) - len(failures)}/{len(results)} valid before deduplication")
        for item in failures:
            print(f"  {item.record_id}: {item.reason}")
