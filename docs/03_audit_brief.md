# 03 — Audit Brief

This is everything a newly assigned auditor would legitimately be given. If something isn't in this brief, the data dictionary ([02_data_model.md](02_data_model.md)), or the database itself, you have to discover it.

## Blind-audit rules

1. **Do not open `generator/` or `ground_truth/`** until Instruction 5 (scoring). They contain the injection logic and the answer key.
2. Work only from `data/raw/retardant_ops.db` (or `data/raw/csv/` in Excel), this brief, and the data dictionary.
3. Save every query you write in `audit/` as a numbered `.sql` file, even the ones that turned out wrong.

## Scope

- **Agency:** fictional. 6 air tanker bases, 3 retardant concentrates, 4 suppliers.
- **Period:** 2025-04-01 → 2026-09-30. **As-of:** 2026-09-30 23:59:59. Anything not in the system by then doesn't exist yet.
- **Question the audit answers:** *Did we pay only for retardant we ordered, received and used? Where not, how much money is exposed, and where are the records unreliable?*

## Business rules (approved)

| Topic | Rule |
|---|---|
| Expected price | Contract price in effect on the receipt date (`receipts.received_at`). If `po_lines.fixed_price = 1`, the PO line price governs. |
| Quantity tolerance | ±0.5% or ±5 gal, whichever is larger, **after converting to a common unit** |
| Price tolerance | ±$0.01 per unit |
| Roll-forward tolerance | ±1% of throughput, in concentrate gallons |
| Units | Receipts are recorded in `GAL` **or** `LB` of concentrate (scale ticket or tank dip). Loads are recorded in **mixed** gallons. Conversions use `products.lb_per_gal` and `products.water_gal_per_conc_gal`. |
| Roll-forward | `opening count + receipts − loads(as concentrate) + adjustments = expected closing`. Compare to the next count. Counts are taken at 23:30 on the last day of each month. Each base+product has an opening count the day before it started. |
| Receipt status | `REVERSED` receipts were keyed wrong and then reversed. Only `POSTED` receipts count. |
| Load status | `CANCELLED` tickets were voided, so nothing left the tank. |
| Credit memos | `invoice_type = 'CREDIT_MEMO'` carries negative quantities and amounts and offsets an earlier invoice. Payments with method `CREDIT` are credit memos applied. |
| Partial payments | Allowed. An invoice can have more than one payment. |
| Vendor references | `manifests.po_number_ref`, `invoices.po_number_ref` and `invoice_lines.bol_number_ref` are typed by the vendor. `loading_records.aircraft_tail` is hand-typed at the pit. None of these are enforced keys. |
| Valid statuses | Listed in `status_codes`. Anything else is a data-quality finding. |

## What you're hunting

You know the error categories from the project brief: duplicate invoices, billed above received, received without a PO, gallons-vs-pounds mismatches, date-order violations, missing or truncated manifests, off-by-a-digit quantities, orphaned loads, stale or inconsistent statuses, and prices that differ from the contract. You also know there are legitimate differences that look like errors.

**The list is not exhaustive**, just as in a real audit. Rates and counts are not disclosed.

## How to record findings (needed for scoring)

Write each finding to the `exceptions` table, one row per flagged record. First register your rule in `exception_rules`. `entity_type` must be one of the following, with `entity_id` set to that table's primary key:

`PURCHASE_ORDER` · `PO_LINE` · `SHIPMENT` · `MANIFEST` · `RECEIPT` · `LOAD` · `INVENTORY_COUNT` · `INVOICE` · `INVOICE_LINE` · `PAYMENT` · `AIRCRAFT`

For roll-forward findings, use `INVENTORY_COUNT` and the **closing** count's `count_id`.

## Running SQL

Nothing needs installing:

```
python tools/runsql.py audit/01_received_without_po.sql
```

Any SQLite client also works. DB Browser for SQLite is a free download, if you want a GUI.
