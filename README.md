# SwiftShip Reconciliation

SwiftShip Logistics, an assignment scenario, runs on three systems that do not talk to each other:
an ERP, carrier tracking and a billing ledger. Late deliveries and billing errors go unnoticed as a
result. This application connects the three, flags each problem and calculates what it could cost.

**[Open the live dashboard](https://swiftship-reconciliation-amrita.streamlit.app/)**

**[Watch the SwiftShip customer walkthrough on Google Drive](https://drive.google.com/file/d/11tcBxBIySP5zPBMvx7-6zbXg9hIDdTZv/view?usp=sharing)**

[![SwiftShip operations overview and exception explorer filtered to LakeFreight Enterprise orders](docs/dashboard.png)](https://swiftship-reconciliation-amrita.streamlit.app/)

## Key findings

| Metric | November 2026 sample | Basis |
| --- | ---: | --- |
| Total exposure | $845.00 | 24 exceptions |
| Late deliveries | $480.00 | Estimated penalties at assumed rates |
| Billing overcharges | $323.00 | 9 bills, potentially recoverable |
| Unmatched invoices | $42.00 | 2 bills, unverified |
| SLA breach rate | 3.93% | 7 of 178 orders |
| Quarantined records | 3 | Open, awaiting correction |

The brief estimates that SwiftShip loses $18,000 a month. The $845 is separate: it is the exposure
found in a small synthetic dataset. It is not confirmed savings, and no money has been recovered.

## Core functionality

- **Ingestion:** validates messy CSV and JSON files. Repeat loads add no duplicates, and unreadable
  records go to quarantine with the exact reason.
- **Reconciliation:** matches ERP, tracking and billing records using fixed rules.
- **Exceptions:** finds SLA breaches, billing overcharges, stalled shipments, and orphan or
  conflicting records. Python calculates every amount in whole cents.
- **Diagnoses and emails:** explains the top three exceptions and drafts a carrier dispute and a
  customer update. Templates take every ID and amount from the database. No LLM is used.
- **Dashboard:** shows KPIs, filters by carrier, tier and exception type, and the three source
  records side by side.
- **Quarantine editor:** corrects a rejected record and replays it through the same validation and
  import. The rejected original is kept.
- **Dirty feed demo:** loads new messy records, including an ERP export with a renamed column, and
  shows the effect. Reset Demo restores the original figures.

Corrections and simulations use a private temporary copy for each session, so they are not saved and
visitors cannot affect each other.

## Technology stack

Python, SQLite, Streamlit, Altair and pytest.

## Local setup

Use Python 3.11 or newer. Python 3.11 is recommended for deployment. In PowerShell:

```powershell
git clone https://github.com/Amrita11y/SwiftShift-fde.git
cd SwiftShift-fde
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m streamlit run app.py
```

On macOS or Linux, activate with `source .venv/bin/activate`. The first start loads the sample data.
No API key is needed.

To run the tests, or to load the files in `data` again after changing them:

```powershell
python -m pytest -q
python -m src.ingestion
```

## Project structure

```text
app.py                  Streamlit dashboard
data/                   Synthetic ERP, tracking and invoice files
outputs/                Diagnoses and email drafts
src/
  ingestion.py          Loading, repeats and conflicts
  validation.py         Record checks and normalisation
  quarantine.py         Rejected records
  reconciliation.py     Matching rules and dollar impact
  diagnosis.py          Root causes
  email_generator.py    Email drafts
  demo.py               Private copies, replay and simulation
  schema.sql            Database tables and checks
tests/                  Automated tests
CUSTOMER_HANDOVER.md    Handover for the VP of Operations
```

## Testing and limitations

SQLite 3.53.4 passed all 168 tests. SQLite 3.34.1 passed 167 and skipped the STRICT-table test.
Every application connection enforces foreign keys.

- The data is synthetic and the report date is fixed at 1 December 2026.
- Penalties of $100 (Enterprise) and $30 (Standard) per late day and the 2% billing tolerance are
  assumptions.
- Files are loaded by command. There are no live connections or feed alerts.
- If many records are quarantined at once, a file layout may have changed. Do not rely on the totals
  until it is fixed.

## Customer handover

[Read the customer handover](CUSTOMER_HANDOVER.md) for the financial findings, 30-day rollout,
incident procedures and recovery targets.
