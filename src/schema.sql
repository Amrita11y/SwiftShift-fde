-- Version 1. Each accepted row retains the original source fields as JSON.
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY CHECK (length(trim(order_id)) > 0),
    shipment_id TEXT NOT NULL,
    carrier TEXT NOT NULL CHECK (length(trim(carrier)) > 0),
    customer_id TEXT NOT NULL,
    customer_tier TEXT NOT NULL CHECK (customer_tier IN ('Enterprise', 'Standard')),
    order_date TEXT NOT NULL,
    promised_at TEXT NOT NULL,
    order_value_usd_cents INTEGER NOT NULL CHECK (order_value_usd_cents >= 0),
    contracted_rate_usd_cents INTEGER NOT NULL CHECK (contracted_rate_usd_cents >= 0),
    order_status TEXT NOT NULL,
    raw_payload TEXT NOT NULL CHECK (json_valid(raw_payload))
) STRICT;

-- External order references may arrive before the ERP export or never match.
CREATE TABLE tracking_events (
    event_id TEXT PRIMARY KEY CHECK (length(trim(event_id)) > 0),
    order_id TEXT NOT NULL CHECK (length(trim(order_id)) > 0),
    carrier TEXT NOT NULL CHECK (length(trim(carrier)) > 0),
    status TEXT NOT NULL CHECK (status IN
        ('PickedUp', 'InTransit', 'Delayed', 'OutForDelivery', 'Delivered')),
    event_timestamp TEXT NOT NULL,
    received_at TEXT NOT NULL,
    raw_payload TEXT NOT NULL CHECK (json_valid(raw_payload))
) STRICT;
CREATE INDEX events_by_order_time ON tracking_events(order_id, event_timestamp);

CREATE TABLE invoices (
    invoice_id TEXT PRIMARY KEY CHECK (length(trim(invoice_id)) > 0),
    order_id TEXT NOT NULL CHECK (length(trim(order_id)) > 0),
    shipment_id TEXT NOT NULL,
    carrier TEXT NOT NULL CHECK (length(trim(carrier)) > 0),
    invoiced_amount_usd_cents INTEGER NOT NULL CHECK (invoiced_amount_usd_cents >= 0),
    refund_claim_usd_cents INTEGER NOT NULL CHECK (refund_claim_usd_cents >= 0),
    invoice_date TEXT NOT NULL,
    raw_payload TEXT NOT NULL CHECK (json_valid(raw_payload))
) STRICT;
CREATE INDEX invoices_by_order_shipment ON invoices(order_id, shipment_id);

-- Invalid input may lack both a readable ID and valid JSON.
CREATE TABLE quarantine (
    quarantine_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('orders', 'tracking', 'invoices')),
    record_id TEXT,
    raw_payload TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    quarantined_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (source, raw_payload)
) STRICT;

-- Version 2. Marks rejected input whose corrected record has since loaded.
CREATE TABLE IF NOT EXISTS quarantine_resolutions (
    quarantine_id INTEGER PRIMARY KEY REFERENCES quarantine(quarantine_id),
    resolved_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;
