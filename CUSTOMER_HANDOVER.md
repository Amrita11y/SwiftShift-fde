# SwiftShip Logistics — Customer Handover

**For the VP of Operations** · Prepared by Amrita Neogi · 31 December 2026

**[Open the live SwiftShip dashboard](https://swiftship-reconciliation-amrita.streamlit.app/)**

## Financial diagnosis and monthly savings opportunity

Disconnected ERP, tracking and billing systems hide delays and incorrect charges. The $18,000 monthly loss is the scenario estimate. **Address billing overcharges first.**

| November 2026 sample | Findings | Exposure |
|---|---:|---:|
| SLA breaches, delivered late | 5 | $320 |
| Overdue without delivery confirmation | 2 | $160 |
| Billing overcharges | 9 | $323 |
| Unmatched invoices | 2 | $42 |
| Stalled shipments | 3 | $0 additional |
| Tracking or status conflicts | 3 | $0 additional |
| **Total** | **24** | **$845** |

Exposure across 21 order IDs spans OakExpress ($369), LakeFreight ($263) and PineParcel ($213). Quarantine is counted separately.

Finance should verify payment status for five repeat bills ($258), one cancelled-order charge ($40) and three above-rate charges ($25). We assume one positive invoice per shipment and 2% tolerance.

At comparable volumes, **$803** combines $323 potential recovery or cost avoidance and $480 potentially preventable future SLA penalties. This excludes $42 unverified and assumes $100 Enterprise or $30 Standard per started late day. Savings depend on actual contracts.

## Day 1 and the next 30 days

Today, manual file loads support matching, exposure calculations, quarantine and draft emails.

| When | Action | SwiftShip support |
|---|---|---|
| Day 1 | Assign all 24 exceptions manually | Operations and Finance owners |
| Week 2 | Connect ERP and carrier feeds | IT access and schedules |
| Week 3 | Connect billing and confirm rules | Finance approval, invoices and contracts |
| Week 4 | Add daily reporting and feed monitoring | IT hosting, user approval and staff training |

## Incident response

**Carrier feed failure**

1. Operations checks the manual feed register, logs missed feeds and pauses affected decisions.
2. Escalate to IT and Operations lead after two hours (proposed).
3. Carrier liaison requests missing data. IT reloads without duplicates.

**Quarantine backlog**

1. Operations checks rejection reasons daily. Pause affected decisions for repeated errors.
2. Escalate to IT above five open records or 24 hours unresolved (proposed).
3. IT coordinates source corrections. IT reloads and verifies “Resolved”. Investigate conflicts and missing IDs manually.

After either incident, Operations and IT verify counts, exposure and quarantine before resuming reporting.

## Proposed 30-day targets

| Measure | Baseline | Target | Owner and source |
|---|---|---|---|
| Recovered or avoided | Unrecorded | $161.50 (50% of $323) | Finance recovery register |
| Bills reviewed | Unrecorded | 9/9 | Finance dispute register |
| SLA breaches | 7/178 (3.93%) | ≤3.5% | Operations shipment records |
| Overcharges on matched invoices | 9/184 (4.89%) | ≤4.5% | Finance invoices |
| Open quarantine | 3 | Correct or escalate all | Operations quarantine list |
| Feeds accounted for | Unrecorded | All | IT feed register |

Three of the five repeat bills total $177. Operations reviews daily, Finance weekly. Finance counts verified credits and refunds as recovered and approved reductions to unpaid invoices as avoided.
