# SwiftShift-fde
Unified logistics reconciliation platform for ERP, carrier tracking, billing integration, exception detection and financial risk analysis.

## SwiftShip Part A — generating the source feeds

Run in PowerShell from the repository root with Python 3.11+ (tested on 3.15.2).
Create the environment once. Calling its interpreter directly avoids changing
PowerShell execution policy. The core pipeline uses the standard library. The dashboard and tests require packages.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\python -m src.generate_data
.\.venv\Scripts\python -m pytest -q
```

**Upgrading from the original seed** — Close the local server and keep a
backup of the old database before switching seed versions. Use a fresh SQLite
file for the new version. The two seeds reuse IDs, so importing one over the
other would quarantine legitimate differences. Identical replays are safe.

The generator overwrites the three output files. Use generate(folder, seed)
with another Path to experiment separately. Seed 42 and the fixed observation
time of 2026-12-01 00:00 UTC make the sample repeatable. Orders begin in November.
These are demo choices. All amounts are USD strings so formatting errors survive
until validation. Invoice dates are calendar dates. Other times use UTC.

| File | Raw rows | What one row represents |
| --- | ---: | --- |
| data/orders.csv | 181 | One ERP order identified by order_id. Includes tier, carrier, shipment, status, order value, agreed shipping rate and promised deadline. |
| data/tracking.json | 713 | One webhook delivery. event_id identifies the event. event_timestamp records when it happened and received_at records arrival. |
| data/invoices.csv | 187 | One invoice identified by invoice_id. shipment_id exposes repeated charges even when IDs differ. refund_claim is separate from the charge. |

Follow order_id across all three feeds. This sample assumes one shipment per order.
The generator first builds consistent rows, then changes specific examples.
The tests use independent expectations and regenerate into a temporary directory.

| Inspect | Why it matters |
| --- | --- |
| O009 and E001-1 | Exact repeats should load only once. |
| O002 | Pickup arrives after OutForDelivery. Sort by event time to reconstruct the journey. |
| O021, I003 and I004 | Slash dates and a dollar prefix are readable variations. |
| E999-1 and I998 | Keep readable evidence even though O999 and O998 are absent. |
| O010, E007-X and I997 | Missing carrier, invalid timestamp and unreadable amount test quarantine handling. |
| I211 through I215 | Copies of I011 through I015 with new IDs are distinct source documents. |
| O022 and O023 | Examples of delayed delivery with a refund claim and an unfinished journey. |

Phase 7 below covers the complete Part A import and replay.

## Phase 4 — SQLite schema

Run `.\.venv\Scripts\python -m src.database` to initialize data/swiftship.sqlite3.
Run `.\.venv\Scripts\python -m pytest -q` to test with temporary databases.
Initialization creates schema version 2 in a transaction and never loads the feeds.
It upgrades a version 1 database by adding quarantine_resolutions. Existing rows stay as they are.
The local database is ignored by Git. Use SQLite 3.38+ with JSON functions.

| Table | Primary key | Purpose |
| --- | --- | --- |
| orders | order_id | One ERP order, including shipment reference, tier, promise and agreed price. |
| tracking_events | event_id | One carrier event. Keep occurrence and receipt times separate. |
| invoices | invoice_id | One billing document. Several may refer to the same shipment. |
| quarantine | quarantine_id | A generated integer identifies rejected input even if the original ID is missing. |
| quarantine_resolutions | quarantine_id | Marks a rejected entry as resolved once its corrected record loads. |

An order may have many events and many invoices. Both use order_id as a logical
reference without a foreign key so an absent ERP row cannot block storage.
Indexes support ordering an order's events by event_timestamp and finding bills
by order_id and shipment_id. Join each feed separately when counting records
to avoid multiplying events by invoices.

The intended timestamp format is UTC ISO 8601 with Z. invoice_date is YYYY-MM-DD.
STRICT tables enforce integer USD cents and checks reject negative amounts.
Original fields including currency remain in raw_payload as JSON. The sample
uses USD only. Quarantine accepts arbitrary text and requires a reason.
Its unique source and raw_payload pair identifies exact repeats, including
rows without IDs. A changed payload can be stored separately.

Primary keys reject repeated IDs. The import phase must still decide whether
a repeat is identical or conflicting, parse dates and amounts, and write
quarantine reasons. Repeating initialization only verifies schema setup.

## Phase 5 — validate without importing

Run `.\.venv\Scripts\python -m src.check_data` from the project root.
Run `.\.venv\Scripts\python -m pytest -q` for regression tests.

The expected dry run accepts 180/181 orders, 712/713 events and 186/187 invoices.
Two repeated IDs remain in those totals. O010 has a blank carrier, E007-X has
a bad event timestamp and I997 has an unreadable amount. No rows are persisted.

Call validate(source, record) in src/validation.py with orders, tracking or
invoices and a decoded record. Result contains source, trimmed ID when readable,
and a JSON snapshot of the original fields, not the original CSV bytes.
A successful result has a schema-ready row and the applied USD rate for money
feeds. A failed result has no row and reports the first error. Text that never
became a record is handled earlier, by src/read_feeds.py.

- Require nonblank text for all contracted fields. Trim whitespace, preserve
  ID case, reject NUL characters and keep extra named fields in the snapshot.
  Missing refund claims are unknown, so zero must be explicit.
- Match tiers and statuses case-insensitively and restore canonical spelling.
  Tiers are Standard and Enterprise. Events allow PickedUp, InTransit, Delayed,
  OutForDelivery and Delivered. The demo ERP also accepts Pending, Confirmed,
  Shipped and Cancelled. Reject a promised deadline before order creation.
- Dates use YYYY-MM-DD or YYYY/MM/DD. Invoice dates stay calendar dates.
  Timestamps require T and HH:MM:SS, optionally Z or a signed HH:MM offset.
  Assume UTC if absent and emit UTC with Z. Reject ambiguous dates, invalid
  calendar values and fractional seconds. Keep event and receipt times separate.
- Require a currency code. Amounts are unsigned decimal strings with an optional
  matching dollar or euro symbol. Reject grouping separators, exponent notation,
  nonfinite values and amounts beyond signed SQLite integer capacity.
  Multiply by USD per unit and 100 using Decimal, then round once, half up.
  src/config.py defines synthetic rates of 1 USD per USD and 1.10 USD per EUR.
  The seed uses only USD. Tests exercise EUR. No network lookup occurs.
- Preserve unmatched references, repeated IDs and arrival order. The dry run
  does not reconcile orders, resolve conflicts or write quarantine entries.

## Phase 6 — store rejected records

Run `.\.venv\Scripts\python -m src.quarantine` to validate the three feeds and
store only row failures. Run `.\.venv\Scripts\python -m pytest -q tests/test_quarantine.py`
to check first write, replay, identity and transaction rollback.

Each entry keeps the source, readable ID (or SQL NULL), JSON snapshot of decoded
fields, first validation error verbatim and UTC insertion time. SQLite assigns
quarantine_id. The snapshot preserves field values, not CSV quoting or file bytes.
A file that cannot be used at all stops the run before any writes. A database failure rolls
back the batch. Valid rows, including readable orphans, are skipped by this command.

The unique key is (source, raw_payload). ON CONFLICT for this key skips the
repeat without updating the original timestamp or reason. The same ID with a
changed rejected payload can produce a second entry. Field order affects payload
text, so reordered JSON keys can count as a new entry. A corrected row does not
erase earlier evidence. When a valid record with the same source and ID loads, or
reloads after a broken file, the importer marks earlier format errors resolved. They
stay visible but leave the quarantine count. An entry stays open while its bad row is
still in the file. Entries without an ID and conflicts with an accepted record also stay
open, because the code cannot tell whether they were fixed. Once resolved, an entry
stays resolved even if the identical bad row returns, so check the import output for
already_quarantined after an outage. The shared save_rejection function also accepts an
explicit conflict reason from the existing importer.

With the seed feeds, an empty quarantine receives O010, E007-X and I997.
An identical repeat reports zero new rows and three already stored.

```sql
SELECT quarantine_id, source, record_id, reason, quarantined_at, raw_payload
FROM quarantine ORDER BY quarantine_id;
```

## Phase 7 — import and verify replay

With the three seed files present, run these commands from the project root.
The importer initializes SQLite automatically. No separate quarantine run is needed.

```powershell
.\.venv\Scripts\python -m src.ingestion
.\.venv\Scripts\python -m src.ingestion
.\.venv\Scripts\python -m pytest -q
```

| Feed | Input | First inserts | First duplicates | First quarantined | Replay duplicates | Replay already quarantined |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Orders | 181 | 179 | 1 | 1 | 180 | 1 |
| Tracking | 713 | 711 | 1 | 1 | 712 | 1 |
| Invoices | 187 | 186 | 0 | 1 | 186 | 1 |

These first-run counts assume empty tables. A populated seed database gives the
replay counts immediately. If Phase 6 ran alone, its three rejections already
exist. Tests use temporary databases so you can verify a fresh run safely.

The first valid row for each order_id, event_id or invoice_id wins. The importer
compares normalized columns except raw_payload. Equivalent timestamp formats
therefore match. Changes only in extra source fields also count as duplicates.
If normalized fields differ, quarantine keeps the incoming payload and lists
the changed columns. The accepted row stays intact. Different invoice IDs
on one shipment remain separate documents.

The one exception is an ERP order where only order_status changed. The stages are
Pending, Confirmed, Shipped, PickedUp, InTransit, Delayed, OutForDelivery, then
Delivered or Cancelled, which are both final. A later stage updates the order and is
counted as updated. An earlier stage is counted as outdated and changes nothing, so
reloading an old export is safe. ERP rows carry no update time, so an order that
goes from Delayed back to InTransit keeps showing Delayed until it moves on. Carrier
scans still hold the live detail. Delivered against
Cancelled is a contradiction and goes to quarantine. So does any change to a
promised date, price or carrier. The latest payload replaces the earlier one, so
keep the export files if you need the status history.

Damaged input is quarantined piece by piece while the rest of the file loads.

| Damage | What happens |
| --- | --- |
| Excel UTF-8 marker at the start of a file | Ignored. The file loads normally. |
| Bytes or characters that are not valid UTF-8 | That record is quarantined. |
| CSV line with an unclosed quote | That line is quarantined with its line number. |
| Cut-off or broken JSON | Complete events load. The broken text is quarantined. |
| Missing file, unusable CSV header or JSON that is not an array | The run stops with a message and saves nothing. |

The importer reads all feeds before writing.
BEGIN IMMEDIATE reserves the SQLite writer before checking existing IDs. All
business and quarantine writes commit together. An unexpected write error
rolls back the whole batch. A rejected row is a handled outcome.

The ingestion tests compare every column across replay, exercise conflicting
IDs in each feed and force an invoice failure after earlier writes to check rollback.

## Part B — local operations dashboard

After installing requirements-dev.txt, run the following from the project root.
For dashboard-only use, install requirements.txt. The app imports the included
seed files if the SQLite file is absent. Tables and records are saved together, so
simultaneous first visits are safe. For an existing empty or stale database,
run ingestion first. Refresh the Streamlit page after changing the data.

```powershell
.\.venv\Scripts\python -m src.ingestion
.\.venv\Scripts\python -m src.reconciliation
.\.venv\Scripts\python -m streamlit run app.py --server.address 127.0.0.1
```

The reconciliation command emits a summary in cents and the three highest
individual exposures with complete source evidence. In Python, use
`report = load()` from src.reconciliation, then
`report["evidence"][finding["order_id"]]`. Missing ERP is None, absent feeds
are empty lists and absent delivery scans have no actual delivery timestamp.
Findings are recomputed from one read-only SQLite snapshot. IDs combine a
rule code with the order or invoice ID. Ranking uses descending cents then ID.
The dashboard filters the investigation list and its subtotal. Overview KPIs,
carrier totals, action priorities and quarantine count remain global.

### Illustrative policy for the November seed

- Cutoff is 2026-12-01 00:00 UTC. Consider orders created by cutoff, scans that
  occurred and arrived by cutoff and bills dated through the cutoff calendar
  date. The seed spans November. This is a snapshot, not a rolling month filter.
- SLA rate uses distinct non-cancelled ERP orders. Carrier scans establish
  delivery. Use the first Delivered scan or cutoff if absent. Strictly past the
  promise, charge each started 24 hours at USD 100 Enterprise or USD 30 Standard.
  These rates are demo assumptions. A later active scan after delivery flags a
  conflict. Cancellation takes precedence over SLA and stall calculations.
- PickedUp, InTransit, Delayed and OutForDelivery are active. More than 48 hours
  since the latest event with no delivery flags a stall. No incremental dollars
  are assigned without a separate loss estimate.
- Assume one shipment per order and one positive bill per shipment. Split
  billing and credits are unsupported. Sort by invoice date then ID. Above
  102% of contract, count the full excess on the first bill. Count subsequent
  bills or cancelled charges in full, once per invoice. Claims add no dollars.
- Keep unmatched orders and shipment mismatches separate. Their invoices are
  unverified exposure at face value. Tracking alone and state conflicts add zero.
  Missing ERP implies Unknown tier. Invoice exposure follows the billed carrier,
  SLA follows ERP. No charge is allocated to more than one action.
- Rank fixes by category exposure, breaking ties by category name. The amounts
  combine potential recoveries, estimates and unverified charges. They are
  neither confirmed losses nor guaranteed monthly savings.

Run `.\.venv\Scripts\python -m pytest -q` for the full suite including the
dashboard interactions. No API key or external data service is required.

### Seed coverage and rolling performance

Seed 42 assigns 180 orders evenly across three carriers before validation.
A clean journey takes 28–71 hours with a 72-hour deadline. The generator
introduces specific test cases after building that baseline. These are
simulations, not measured failure rates or claims about any carrier.

| Scenario | Source IDs |
| --- | --- |
| Delivered late | O022, O035, O064, O105, O149 |
| Overdue and stalled | O023, O080 |
| Stalled before deadline | O136 |
| Above contract tolerance | I031, I076, I151 |
| Billed after cancellation | I091 |
| ERP still in transit despite a delivery scan | O112 |
| Missing ERP after quarantine | O010, including I010 and associated scans |

The chart uses 24 complete seven-day UTC windows ending November 7–30.
It weights orders equally by promised date. Hover to see the window counts
and final-day counts. Overlapping points must never be added together.
The global SLA KPI uses all 178 valid non-cancelled orders, including O136
whose deadline is in December. The November chart excludes that future promise.

Stalls direct operations to investigate. Only an overdue promise incurs the
estimated SLA charge. The same invoice can contribute once, even if both
duplicate and above tolerance. The tests check exact expected IDs against
an independent fixture, calculate a separate SQL ledger from source records,
and verify every rolling point against delivery timestamps.

For the supplied seed the 1,081 input rows give 1,076 accepted records,
two repeats and three quarantine entries. The dashboard reports 24 findings,
including seven SLA breaches and nine billing exceptions. Estimated penalties
are USD 480, potential billing recoveries USD 323 and unmatched invoices USD 42.

### Inspect an exception

Select a table row or use the keyboard-accessible selector above the evidence
panels. Search matches related order, shipment, tracking event and invoice IDs,
including the original invoice for a duplicate charge. The three filters combine
with search. Column headers sort the table. Reset filters restores all rows.
The Invoice column names the invoice flagged by a billing rule. Other rows
can still have linked bills in the evidence panel.

Try I213 to compare it with I013, or I998 to see missing ERP and tracking
records. On narrow screens the three source panels stack in reading order.
The sidebar theme switch stores only the light/dark choice in a browser cookie.
Quarantine inspection is read-only. Delivery performance has three views.
The rolling chart uses November deadlines. Shipments and Daily volume use all
eligible promises, including future dates. Selecting a shipment mark shows its
own source panels below the plot without changing the exception selection.

## Part C — diagnoses and email drafts

After importing the data, run these commands from the project root.
The first writes the files in outputs. The second rebuilds the same text from
the database and fails if a saved file is missing or differs.

```powershell
.\.venv\Scripts\python -m src.email_generator
.\.venv\Scripts\python -m src.email_generator --check
```

| File | Contents |
| --- | --- |
| outputs/diagnoses.md | Root cause and next step for the three highest individual exposures. |
| outputs/carrier_dispute.md | Dispute notice for the highest billing exception with a matching ERP order. |
| outputs/customer_update.md | Update for the highest overdue shipment last scanned in transit. |

Individual exceptions rank by descending cents, then exception ID. This is
separate from the priority fixes, which rank whole categories. Penalties are
estimates based on the demo rates above.

Code templates fill in every ID, time and amount from the database. No LLM is
used. A diagnosis states what the records show and says when they do not
establish why the carrier was late. The dashboard shows the same text with a
download button for each draft. Nothing in this project can send an email.

tests/test_email_generator.py compares the wording with direct SQL queries and
confirms that altered files and evidence from another order are rejected.
