-- typeof checks give the type safety of STRICT tables, which need SQLite 3.37. Some hosts are older.
-- Version 1. Each accepted row retains the original source fields as JSON.
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY NOT NULL CHECK (typeof(order_id) = 'text' AND length(trim(order_id)) > 0),
    shipment_id TEXT NOT NULL CHECK (typeof(shipment_id) = 'text'),
    carrier TEXT NOT NULL CHECK (typeof(carrier) = 'text' AND length(trim(carrier)) > 0),
    customer_id TEXT NOT NULL CHECK (typeof(customer_id) = 'text'),
    customer_tier TEXT NOT NULL CHECK (typeof(customer_tier) = 'text' AND customer_tier IN ('Enterprise', 'Standard')),
    order_date TEXT NOT NULL CHECK (typeof(order_date) = 'text'),
    promised_at TEXT NOT NULL CHECK (typeof(promised_at) = 'text'),
    order_value_usd_cents INTEGER NOT NULL CHECK (typeof(order_value_usd_cents) = 'integer' AND order_value_usd_cents >= 0),
    contracted_rate_usd_cents INTEGER NOT NULL CHECK (typeof(contracted_rate_usd_cents) = 'integer' AND contracted_rate_usd_cents >= 0),
    order_status TEXT NOT NULL CHECK (typeof(order_status) = 'text'),
    raw_payload TEXT NOT NULL CHECK (typeof(raw_payload) = 'text' AND json_valid(raw_payload))
);

-- External order references may arrive before the ERP export or never match.
CREATE TABLE tracking_events (
    event_id TEXT PRIMARY KEY NOT NULL CHECK (typeof(event_id) = 'text' AND length(trim(event_id)) > 0),
    order_id TEXT NOT NULL CHECK (typeof(order_id) = 'text' AND length(trim(order_id)) > 0),
    carrier TEXT NOT NULL CHECK (typeof(carrier) = 'text' AND length(trim(carrier)) > 0),
    status TEXT NOT NULL CHECK (typeof(status) = 'text' AND status IN
        ('PickedUp', 'InTransit', 'Delayed', 'OutForDelivery', 'Delivered')),
    event_timestamp TEXT NOT NULL CHECK (typeof(event_timestamp) = 'text'),
    received_at TEXT NOT NULL CHECK (typeof(received_at) = 'text'),
    raw_payload TEXT NOT NULL CHECK (typeof(raw_payload) = 'text' AND json_valid(raw_payload))
);
CREATE INDEX events_by_order_time ON tracking_events(order_id, event_timestamp);

CREATE TABLE invoices (
    invoice_id TEXT PRIMARY KEY NOT NULL CHECK (typeof(invoice_id) = 'text' AND length(trim(invoice_id)) > 0),
    order_id TEXT NOT NULL CHECK (typeof(order_id) = 'text' AND length(trim(order_id)) > 0),
    shipment_id TEXT NOT NULL CHECK (typeof(shipment_id) = 'text'),
    carrier TEXT NOT NULL CHECK (typeof(carrier) = 'text' AND length(trim(carrier)) > 0),
    invoiced_amount_usd_cents INTEGER NOT NULL CHECK (typeof(invoiced_amount_usd_cents) = 'integer' AND invoiced_amount_usd_cents >= 0),
    refund_claim_usd_cents INTEGER NOT NULL CHECK (typeof(refund_claim_usd_cents) = 'integer' AND refund_claim_usd_cents >= 0),
    invoice_date TEXT NOT NULL CHECK (typeof(invoice_date) = 'text'),
    raw_payload TEXT NOT NULL CHECK (typeof(raw_payload) = 'text' AND json_valid(raw_payload))
);
CREATE INDEX invoices_by_order_shipment ON invoices(order_id, shipment_id);

-- Invalid input may lack both a readable ID and valid JSON.
CREATE TABLE quarantine (
    quarantine_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK (typeof(source) = 'text' AND source IN ('orders', 'tracking', 'invoices')),
    record_id TEXT CHECK (typeof(record_id) IN ('text', 'null')),
    raw_payload TEXT NOT NULL CHECK (typeof(raw_payload) = 'text'),
    reason TEXT NOT NULL CHECK (typeof(reason) = 'text' AND length(trim(reason)) > 0),
    quarantined_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) CHECK (typeof(quarantined_at) = 'text'),
    UNIQUE (source, raw_payload)
);

-- Version 2. Marks rejected input whose corrected record has since loaded.
CREATE TABLE IF NOT EXISTS quarantine_resolutions (
    quarantine_id INTEGER PRIMARY KEY REFERENCES quarantine(quarantine_id),
    resolved_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) CHECK (typeof(resolved_at) = 'text')
);
