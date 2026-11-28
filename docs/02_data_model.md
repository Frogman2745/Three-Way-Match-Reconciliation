# 02 — Data Model & Data Dictionary

**Status:** APPROVED v0.2 (2026-10-09). v0.2 adds `po_lines.fixed_price`, `invoice_lines.bol_number_ref`, role `BUYER`, payment method `CREDIT`.
**DDL:** [`sql/schema.sql`](../sql/schema.sql) — 20 tables, builds cleanly on SQLite 3.50.4 with `PRAGMA foreign_keys = ON`.

> Everything here is fictional: the agency, suppliers, bases, aircraft, people, contract numbers, and the product constants (density, mix ratio). The constants are plausible-looking placeholders, **not** verified properties of any real retardant product.

---

## 1. The flow the schema models

```
ORDER                 DELIVER                                CONSUME                       PAY
purchase_orders ─┐    shipments ── manifests (vendor doc)    loading_records (mixed gal)   invoices ── invoice_lines
  └ po_lines ────┼──► receipts (concentrate, GAL or LB) ───► pooled stock per base+product  payments
                 │                                           inventory_adjustments
contract_prices ─┘                                           inventory_counts (tank reading)
```

**Three-way match** = `po_lines` ↔ `receipts` ↔ `invoice_lines`, with `manifests` as supporting evidence.
**Roll-forward** (per base + product, in concentrate gallons):

```
opening count + Σ receipts(→ conc gal) − Σ COMPLETED loads(mixed gal ÷ (1 + mix ratio)) + Σ adjustments
  = expected closing      vs.      next inventory_counts reading  →  variance
```

## 2. Entity-relationship diagram

```mermaid
erDiagram
    suppliers ||--o{ purchase_orders : "receives"
    suppliers ||--o{ contract_prices : "has"
    products  ||--o{ contract_prices : "priced in"
    bases     ||--o{ purchase_orders : "ship-to"
    purchase_orders ||--|{ po_lines : "contains"
    products  ||--o{ po_lines : "ordered as"
    suppliers ||--o{ shipments : "sends"
    bases     ||--o{ shipments : "destination"
    shipments ||--o| manifests : "documented by (0 or 1)"
    shipments ||--o{ receipts : "received as"
    po_lines  |o--o{ receipts : "fulfilled by (nullable)"
    bases     ||--o{ receipts : "at"
    bases     ||--o{ loading_records : "at"
    products  ||--o{ loading_records : "of"
    bases     ||--o{ inventory_adjustments : ""
    bases     ||--o{ inventory_counts : ""
    suppliers ||--o{ invoices : "bills"
    invoices  ||--|{ invoice_lines : "contains"
    invoices  ||--o{ payments : "paid by"
    exception_rules ||--o{ exceptions : "classifies"
    personnel ||--o{ receipts : "received_by"
```

Not drawn as relationships (on purpose, these are **text** references you must match):
`manifests.po_number_ref → purchase_orders.po_number`, `invoices.po_number_ref → purchase_orders.po_number`, `loading_records.aircraft_tail → aircraft.tail_number`.

## 3. Design decisions you must be able to defend

| # | Decision | Why | What you'd say if challenged |
|---|---|---|---|
| D1 | **Agency-created records use FKs; vendor/outside documents use text references.** | That is how real AP and logistics data looks. Vendors type your PO number on their paperwork; your ERP does not control it. | "Matching on a vendor's free-text PO reference is half the job. Truncated or mistyped references are a real error class." |
| D2 | **Header/line split for POs and invoices, single-grain for shipments and receipts.** | A PO or an invoice can cover several products. A bulk tanker truck carries one product. | "I normalized where the business allows multiple items per document, and didn't where it doesn't." |
| D3 | **Pooled inventory.** Loads do not reference receipts. | Retardant goes into a common tank. Nobody can say *which* delivery a load came from. | "So 'loaded before received' is a running-balance test (window function), not a row-to-row date comparison." |
| D4 | **Mix step modeled (Option A).** Receipts are in concentrate GAL or LB. Loads are in mixed gallons. Conversions live on `products`. | This matches base operations and creates the units trap. | "The roll-forward runs in concentrate gallons. I convert LB→GAL with density and mixed→concentrate with the mix ratio." |
| D5 | **`received_at` and `posted_at` are separate columns.** | Late posting is the #1 innocent cause of date-order flags (your Q3 answer). | "I test physical dates, and I report posting lag as its own data-quality metric." |
| D6 | **Status columns have no CHECK constraint. Valid codes live in `status_codes`.** | Imported data contains `Paid`, `PD`, trailing spaces. A CHECK constraint would reject them and hide the problem. | "Constraints on landing tables hide data-quality problems. I validate with an anti-join and report the violations." |
| D7 | **`vendor_invoice_number` is not unique.** | Duplicate invoices are an error you're meant to *find*, so the schema can't prevent them. | "In production I'd add a soft-duplicate check at entry. In this audit dataset, I detect them." |
| D8 | **Effective-dated `contract_prices`.** | A contract price change mid-period is legitimate. Comparing against one flat price would false-positive. | "Price checks join on the price in effect on a specific date, and *which* date is a business rule." See open question Q-A. |
| D9 | **`CREDIT_MEMO` invoice type, `REVERSED` receipts, `CANCELLED` loads.** | These are the trap rows that look like errors (or like duplicates) but aren't. | "Filter on status before you aggregate, or you double-count." |
| D10 | **One polymorphic `exceptions` table** (`entity_type` + `entity_id`). | Every rule writes to one place, and the dashboard reads one table. | Trade-off: no FK on `entity_id`. "I accepted that for a single exception queue. The UNIQUE key stops the same rule flagging the same record twice." |
| D11 | **The generator never writes to `exceptions`.** The ground-truth log is a separate file outside the DB. | Keeps your audit honest. | "My findings and the answer key never touched the same storage." |

## 4. Error-type traceability (can the schema hold every injected error?)

| Error type (injected or trap) | Lives in | How an audit would see it |
|---|---|---|
| Duplicate invoice | `invoices` | Same `supplier_id` + `vendor_invoice_number` (exact), or same supplier, amount and near date (fuzzy). Window function. |
| Billed qty > received qty | `invoice_lines` vs `receipts` via `po_number_ref` → `po_lines` | **Fan-out trap:** aggregate receipts per PO line *before* joining to invoice lines. |
| Received without PO | `receipts.po_line_id IS NULL` | Simple filter, then $ exposure via contract price. |
| UoM mismatch (GAL vs LB) | `receipts.uom`, `invoice_lines.uom`, `po_lines.uom` | Compare after converting with `products.lb_per_gal`. |
| Date-order violations | `receipts`, `loading_records`, `invoices`, `payments` | Running balance going negative; invoice before receipt; payment before invoice. |
| Missing / truncated manifest | `shipments` LEFT JOIN `manifests`; NULL fields; `po_number_ref` not resolving | Anti-join and NULL checks. |
| Off-by-a-digit quantity | `receipts.qty_received` vs `manifests.declared_qty`; `mixed_gal_loaded` vs `aircraft.max_load_mixed_gal` | Ratio ≈ 10× or 0.1×; load exceeds aircraft capacity. |
| Orphaned loading record | `loading_records.aircraft_tail` not in `aircraft`; base+product with no stock | Anti-join and running balance. |
| Stale / inconsistent status | Any `status_code`; `aircraft.status_updated_at`; PO `CLOSED` with an open line; invoice `PAID` with no payment | Anti-join against `status_codes`; cross-table consistency. |
| Price ≠ contract | `invoice_lines.unit_price` vs `contract_prices` (date-effective) | Join on the date range; compare with tolerance. |
| **Split delivery (legit)** | Several `receipts` rows per `po_line_id` | Must **not** flag. Sum before comparing. |
| **Rounding noise (legit)** | Any NUMERIC | Must **not** flag. Compare with a tolerance, never `=`. |
| **Traps** | Price change mid-contract, credit memos, reversed receipts, cancelled loads, late posting | Must **not** flag. |

All 12 required types plus 5 traps have a home, so the schema is sufficient for Instruction 3.

## 5. SQLite vs. PostgreSQL vs. SQL Server — dialect notes

| Topic | SQLite (this project) | PostgreSQL | SQL Server | Why it matters here |
|---|---|---|---|---|
| Dates | No date type. `DATE`/`TIMESTAMP` stored as ISO-8601 TEXT (`'2025-06-04 14:30:00'`). | Native `DATE`, `TIMESTAMP` | `DATE`, `DATETIME2` | ISO text sorts correctly, so date comparisons still work. Never store `6/4/2025`. |
| Date math | `julianday(b) - julianday(a)`, `date(x, '+30 day')` | `b - a`, `x + INTERVAL '30 days'` | `DATEDIFF(day, a, b)`, `DATEADD(day, 30, x)` | **Not portable.** Isolate date math in CTEs so it's easy to swap. |
| NUMERIC(12,2) | Type *affinity* only. Values are stored as REAL (binary float) or INTEGER. **Not exact.** | Exact decimal | Exact decimal | **Rounding noise is real in SQLite.** Always `ROUND()` and use tolerances. |
| Type enforcement | Loose: `'4,500'` can sit in a NUMERIC column as TEXT | Strict: rejected | Strict: rejected | Check `typeof(col)` in SQLite data-quality checks. |
| Booleans | INTEGER 0/1 | `BOOLEAN` | `BIT` | Used 0/1 everywhere for portability. |
| Surrogate keys | `INTEGER PRIMARY KEY` (rowid alias) | `GENERATED ALWAYS AS IDENTITY` | `IDENTITY(1,1)` | The generator supplies explicit IDs, so the DDL ports unchanged. |
| Foreign keys | **Off by default.** Needs `PRAGMA foreign_keys = ON` on every connection | Always on | Always on | Easy to forget. A beginner's DB silently accepts orphans. |
| Text comparison | Case-**sensitive** `=` by default | Case-sensitive | Usually case-**insensitive** (default collation `..._CI_AS`) | `'Paid' <> 'PAID'` in SQLite and Postgres, but **equal** in SQL Server. A status-code check that works here can silently miss rows there. |
| String concat | `\|\|` | `\|\|` | `+` or `CONCAT()` | `CONCAT()` works in all three (SQLite 3.44+). |
| Row limiting | `LIMIT n` | `LIMIT n` / `FETCH FIRST` | `TOP n` / `OFFSET…FETCH` | |
| Window functions | Yes (3.25+) | Yes | Yes | Duplicate detection and running balances. |
| FULL OUTER JOIN | Yes (3.39+) | Yes | Yes | Useful for "on manifest but not received, or received but not on manifest". |

## 6. Data dictionary

Conventions: `PK` primary key, `FK` foreign key, `TXT-REF` unenforced text reference. Quantities are concentrate units unless the name says *mixed*. Money has 2 decimals and unit prices have 4.

### Reference / master data

**`bases`**: one row per fictional air base.
| Column | Type | Null | Meaning |
|---|---|---|---|
| base_id | INTEGER | PK | Surrogate key |
| base_code | VARCHAR(10) | no, unique | Short code, e.g. `NRB` |
| base_name | VARCHAR(100) | no | Fictional base name |
| region | VARCHAR(20) | no | Fictional region (e.g. NORTH, SOUTH) |
| conc_capacity_gal | NUMERIC(12,2) | no | Concentrate storage capacity. An on-hand balance above this is a data-quality flag. |
| is_active | INTEGER 0/1 | no | Base in service |

**`products`**: one row per retardant concentrate product.
| Column | Type | Null | Meaning |
|---|---|---|---|
| product_id | INTEGER | PK | |
| product_code | VARCHAR(20) | no, unique | e.g. `RX-100` (fictional) |
| product_name | VARCHAR(100) | no | |
| lb_per_gal | NUMERIC(8,4) | no | Concentrate density, for LB→GAL conversion. **Fictional constant.** |
| water_gal_per_conc_gal | NUMERIC(8,4) | no | Mix ratio. Mixed gal = conc gal × (1 + ratio). **Fictional constant.** |
| is_active | INTEGER 0/1 | no | |

**`suppliers`**
| Column | Type | Null | Meaning |
|---|---|---|---|
| supplier_id | INTEGER | PK | |
| supplier_code | VARCHAR(10) | no, unique | |
| supplier_name | VARCHAR(100) | no | Fictional company |
| payment_terms_days | INTEGER | no | Net terms. Used for days-to-pay and early/late payment checks |
| is_active | INTEGER 0/1 | no | |

**`contract_prices`**: grain is one price per supplier + product + effective period.
| Column | Type | Null | Meaning |
|---|---|---|---|
| contract_price_id | INTEGER | PK | |
| supplier_id | INTEGER | FK suppliers | |
| product_id | INTEGER | FK products | |
| contract_number | VARCHAR(20) | no | Fictional |
| price_uom | VARCHAR(5) | no | `GAL` or `LB`, the unit the price is quoted in |
| unit_price | NUMERIC(12,4) | no | Contracted price per `price_uom` |
| effective_from | DATE | no | Inclusive start |
| effective_to | DATE | yes | Inclusive end. NULL = still in force. Periods must not overlap (a check you'll write). |

**`personnel`**: fictional staff, generated names only.
| Column | Type | Null | Meaning |
|---|---|---|---|
| person_id | INTEGER | PK | |
| employee_code | VARCHAR(10) | no, unique | |
| full_name | VARCHAR(100) | no | Generated fictional name |
| role_code | VARCHAR(20) | no | BASE_MGR, RECEIVER, LOADER, BUYER, AP_CLERK, AP_APPROVER |
| home_base_id | INTEGER | FK bases, null | NULL = HQ staff (AP) |
| active_from / active_to | DATE | to: null | Employment window. A receipt by someone outside their window is a data-quality flag. |

**`aircraft`**
| Column | Type | Null | Meaning |
|---|---|---|---|
| aircraft_id | INTEGER | PK | |
| tail_number | VARCHAR(10) | no, unique | Fictional format `XT-###` (chosen so it can't collide with real registrations) |
| aircraft_type | VARCHAR(30) | no | SEAT / LAT / VLAT (generic size classes) |
| max_load_mixed_gal | NUMERIC(10,2) | no | Capacity. A load above it suggests an off-by-a-digit error. |
| status_code | VARCHAR(20) | no | See `status_codes` (AIRCRAFT) |
| status_updated_at | TIMESTAMP | no | Staleness check: status not updated in N days during fire season |

**`status_codes`**: the valid-values catalog. PK is (`entity_name`, `status_code`).
| Column | Type | Meaning |
|---|---|---|
| entity_name | VARCHAR(20) | PO, SHIPMENT, RECEIPT, LOAD, INVOICE, AIRCRAFT, EXCEPTION |
| status_code | VARCHAR(20) | Valid code, upper case |
| description | VARCHAR(200) | |
| is_terminal | INTEGER 0/1 | 1 = final state (CLOSED, PAID, VOID…) |

### Procure

**`purchase_orders`**: one row per PO header.
| Column | Type | Null | Meaning |
|---|---|---|---|
| po_id | INTEGER | PK | |
| po_number | VARCHAR(20) | no, unique | `PO-YYYY-#####`. This is what vendors are *supposed* to quote back. |
| supplier_id | INTEGER | FK | |
| ship_to_base_id | INTEGER | FK bases | |
| order_date | DATE | no | A receipt before this date is a date-order flag |
| status_code | VARCHAR(20) | no | OPEN / CLOSED / CANCELLED. Must agree with line `receipt_complete` flags |
| created_by | INTEGER | FK personnel | |

**`po_lines`**: one row per product per PO.
| Column | Type | Null | Meaning |
|---|---|---|---|
| po_line_id | INTEGER | PK | |
| po_id | INTEGER | FK | |
| line_no | INTEGER | no | Unique within PO |
| product_id | INTEGER | FK | |
| qty_ordered | NUMERIC(12,2) | no | In `uom` |
| uom | VARCHAR(5) | no | `GAL` or `LB` |
| unit_price | NUMERIC(12,4) | no | Price on the PO. Should equal the contract price (rule TBD, Q-A) |
| receipt_complete | INTEGER 0/1 | no | **Receiving closed.** 0 means a billed-vs-received gap may only be timing |
| fixed_price | INTEGER 0/1 | no | 1 = explicitly negotiated price; the PO price overrides the receipt-date contract price |

### Deliver

**`shipments`**: one truck, one product (advance ship notice).
| Column | Type | Null | Meaning |
|---|---|---|---|
| shipment_id | INTEGER | PK | |
| supplier_id | INTEGER | FK | |
| dest_base_id | INTEGER | FK bases | |
| bol_number | VARCHAR(30) | no | Bill of lading |
| carrier_name | VARCHAR(100) | no | Fictional carrier |
| ship_date / expected_arrival | DATE | no | |
| status_code | VARCHAR(20) | no | IN_TRANSIT / DELIVERED / CANCELLED |

**`manifests`**: the vendor's document, 0 or 1 per shipment.
| Column | Type | Null | Meaning |
|---|---|---|---|
| manifest_id | INTEGER | PK | |
| shipment_id | INTEGER | FK, unique | No row = **missing manifest** |
| manifest_number | VARCHAR(30) | no | |
| po_number_ref | VARCHAR(30) | yes | **TXT-REF**. May be truncated (`PO-2025-004`) or mistyped |
| product_code_ref | VARCHAR(20) | yes | **TXT-REF** to `products.product_code` |
| declared_qty / declared_uom | NUMERIC / VARCHAR | yes | What the vendor says is on the truck. NULL = **truncated** |
| seal_number | VARCHAR(20) | yes | Tamper-seal ID |
| issued_date | DATE | yes | |

**`receipts`**: what the base physically accepted. Grain is one row per truck unloaded.
| Column | Type | Null | Meaning |
|---|---|---|---|
| receipt_id | INTEGER | PK | |
| receipt_number | VARCHAR(20) | no, unique | |
| base_id | INTEGER | FK | |
| shipment_id | INTEGER | FK, null | NULL = arrived with no ship notice |
| po_line_id | INTEGER | FK, null | **NULL = received without a PO** |
| product_id | INTEGER | FK | |
| received_at | TIMESTAMP | no | Physical unload time. **Use this for date-order logic.** |
| posted_at | TIMESTAMP | no | System entry time. Lag = data-quality metric |
| qty_received / uom | NUMERIC / VARCHAR | no | `GAL` or `LB`. The UoM may differ from the PO |
| received_by | INTEGER | FK personnel | |
| status_code | VARCHAR(20) | no | POSTED / REVERSED. **Exclude REVERSED** |

### Consume

**`loading_records`**: one row per load ticket from the base log.
| Column | Type | Null | Meaning |
|---|---|---|---|
| load_id | INTEGER | PK | |
| load_ticket_number | VARCHAR(20) | no | Not unique, since raw logs contain duplicates |
| base_id / product_id | INTEGER | FK | Pool the load draws from |
| aircraft_tail | VARCHAR(10) | no | **TXT-REF** to `aircraft.tail_number`. Unmatched = orphan candidate |
| incident_ref | VARCHAR(20) | yes | Fictional incident number |
| loaded_at | TIMESTAMP | no | |
| mixed_gal_loaded | NUMERIC(10,2) | no | **Mixed** gallons. Divide by (1 + ratio) for concentrate |
| loaded_by | INTEGER | FK, null | |
| status_code | VARCHAR(20) | no | COMPLETED / CANCELLED. **Exclude CANCELLED** |

**`inventory_adjustments`**: documented losses and corrections, in concentrate gallons, signed.
| Column | Type | Null | Meaning |
|---|---|---|---|
| adjustment_id | INTEGER | PK | |
| base_id / product_id | INTEGER | FK | |
| adjusted_at | TIMESTAMP | no | |
| qty_conc_gal | NUMERIC(12,2) | no | Negative = removed from stock |
| reason_code | VARCHAR(20) | no | SPILL, TANK_CLEANOUT, CALIBRATION, TRANSFER_OUT, TRANSFER_IN |
| approved_by | INTEGER | FK, null | NULL approval = control gap |
| note | VARCHAR(200) | yes | |

**`inventory_counts`**: physical tank readings, month-end.
| Column | Type | Null | Meaning |
|---|---|---|---|
| count_id | INTEGER | PK | |
| base_id / product_id | INTEGER | FK | |
| counted_at | TIMESTAMP | no | |
| qty_conc_gal | NUMERIC(12,2) | no | Actual on-hand |
| counted_by | INTEGER | FK | |

### Pay

**`invoices`**: one row per vendor invoice or credit memo.
| Column | Type | Null | Meaning |
|---|---|---|---|
| invoice_id | INTEGER | PK | |
| supplier_id | INTEGER | FK | Resolved by the AP clerk at entry |
| vendor_invoice_number | VARCHAR(30) | no | **Not unique.** Duplicate-invoice detection key |
| invoice_type | VARCHAR(12) | no | `INVOICE` or `CREDIT_MEMO`. A credit memo is **not** a duplicate |
| po_number_ref | VARCHAR(30) | yes | **TXT-REF** to `purchase_orders.po_number` |
| invoice_date | DATE | no | Vendor's date |
| ap_received_date | DATE | no | When AP got it |
| header_total | NUMERIC(12,2) | no | Vendor's stated total. Should equal Σ `line_amount` |
| status_code | VARCHAR(20) | no | RECEIVED / APPROVED / ON_HOLD / PAID / VOID |
| entered_by / approved_by | INTEGER | FK | Same person on both = segregation-of-duties flag (bonus check) |

**`invoice_lines`**
| Column | Type | Null | Meaning |
|---|---|---|---|
| invoice_line_id | INTEGER | PK | |
| invoice_id | INTEGER | FK | |
| line_no | INTEGER | no | |
| product_id | INTEGER | FK | |
| qty_billed / uom | NUMERIC / VARCHAR | no | Negative on credit memos |
| unit_price | NUMERIC(12,4) | no | Compare to the contract and the PO |
| line_amount | NUMERIC(12,2) | no | Should ≈ qty × price (rounding tolerance) |
| bol_number_ref | VARCHAR(30) | yes | **TXT-REF** to `shipments.bol_number`; ties the line to one delivery |

**`payments`**
| Column | Type | Null | Meaning |
|---|---|---|---|
| payment_id | INTEGER | PK | |
| invoice_id | INTEGER | FK | One invoice can have several payments (partial pay) |
| payment_date | DATE | no | Before invoice date = date-order flag |
| amount_paid | NUMERIC(12,2) | no | Σ over the invoice should not exceed the approved amount |
| payment_method | VARCHAR(10) | no | EFT / CHECK / CREDIT (credit memo applied, negative amount) |
| payment_reference | VARCHAR(30) | no | |

### Audit output (written by you, not the generator)

**`exception_rules`**: rule catalog, one row per check you write.
**`exceptions`**: one row per (rule, record) flagged. Key columns: `rule_code`, `entity_type` + `entity_id` (what was flagged), `severity` (1 critical … 4 info), `dollar_exposure`, `status_code` (OPEN / IN_REVIEW / RESOLVED / FALSE_POSITIVE), `detected_at` / `resolved_at` (feeds the days-to-resolve KPI). It is unique on (`rule_code`, `entity_type`, `entity_id`).

## 7. Approved business rules (2026-10-09)

- **Price rule:** Expected price = contract price in effect on the **physical receipt date** (`receipts.received_at`), unless `po_lines.fixed_price = 1`, in which case the PO line price governs.
- **Tolerances (review thresholds, not proof of wrongdoing):** quantity ±0.5% or ±5 gal, whichever is larger, after conversion to a common unit. Price ±$0.01 per unit. Roll-forward ±1% of throughput, in concentrate-equivalent gallons.
- **Scale:** 6 bases, 3 products, 4 suppliers, 2025-04-01 → 2026-09-30, ~9,000 loads, summer ≈ 5× winter, opening balance and month-end counts for every base+product.
- **Assumption:** conversion factors (`lb_per_gal`, mix ratio) are constant for the whole period. If they changed, they would need effective dating like `contract_prices`.
