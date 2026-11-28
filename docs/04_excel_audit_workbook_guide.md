# Excel rebuild: three-way match and inventory audit

This is an independent Excel/Power Query implementation plan, not an import of
SQL results. Use only `data/raw/csv/` as inputs. Do not open `generator/` or
`ground_truth/` until the scoring stage. Preserve raw text columns exactly.

## Workbook layout

Create `reconciliation_audit.xlsx` with worksheets `Control`, `Exceptions`,
`Reconciliation`, `Inventory`, and `DQ`. In **Data > Get Data > From Text/CSV**,
import the 18 source CSVs as connection-only queries, then load the small
reference tables (`bases`, `products`, `suppliers`, `status_codes`) to tables.
Set ids and quantities to whole/decimal numbers; set timestamps to Date/Time;
keep BOL, PO, invoice number, tail, and status fields as text. Disable Excel's
automatic column type detection for identifier text. Keep query names prefixed
`src_`, `prep_`, and `check_` so the lineage is visible.

In `Control`, enter the approved thresholds: `QtyPct=0.005`, `QtyFloorGal=5`,
`PricePerUnit=0.01`, `RollPct=0.01`. Put the database as-of date in a separate
cell. Do not alter a threshold just because a result looks inconvenient.

## Reusable preparation queries

1. `prep_Receipts`: merge `src_receipts` to `src_products` on `product_id`.
   Add `conc_gal = if [uom]="LB" then [qty_received]/[lb_per_gal]
   else if [uom]="GAL" then [qty_received] else null`. Keep `status_code` raw;
   add `is_posted = [status_code]="POSTED"` as a separate column. Never filter
   nonstandard statuses out of the source query.
2. `prep_Loads`: merge products and add
   `conc_gal = [mixed_gal_loaded]/(1+[water_gal_per_conc_gal])` and
   `is_completed = [status_code]="COMPLETED"`. Preserve cancelled and odd
   statuses for the DQ page.
3. `prep_InvoiceLines`: merge `src_invoice_lines` to `src_invoices` on
   `invoice_id`, then products on `product_id`; retain `invoice_line_id`.
   Add `billed_conc_gal` using the same GAL/LB conversion. Filter the *audit
   view* to `invoice_type="INVOICE"` and `status_code<>"VOID"`, but leave the
   raw source intact.
4. `prep_ShipmentKey`: group `src_shipments` by `supplier_id,bol_number` and
   calculate `shipment_count`. Only a count of one gives an unambiguous
   shipment id and destination base. Merge invoice lines to this grouped key
   with a **left outer** join.
5. `prep_ReceiptByDelivery`: filter posted receipts, then group by
   `shipment_id,product_id` and sum `conc_gal`; separately group *all* receipts
   at the same key to count nonstandard statuses. Merge these groups to the
   invoice-side table, again left outer. Replace a missing accepted receipt
   sum with zero **only in the comparison calculation**, retaining a missing
   flag for the reviewer.

Power Query merge rule: group each many-side table to the target grain *before*
joining. After every merge, compare `Table.RowCount` before and after. An
unexpected increase means fan-out; a decrease after a left join means an
incorrect filter or expansion. Never sum gallons and pounds in the same column.

## Rebuild each check

| SQL check | Excel / Power Query method | Record grain |
|---|---|---|
| 01 receipt without PO | Filter `prep_Receipts` to posted and blank `po_line_id`; left merge shipments for supplier | receipt_id |
| 02 duplicate invoices | Normalize number with `Text.Upper(Text.Trim(...))`; group by supplier+number. Separately fingerprint at one row/invoice using BOL, product, quantity, unit, price, amount **and line occurrence counts**. Exclude credit memos. Flag the later invoice id. | invoice_id |
| 03 billed above received | Merge `prep_InvoiceLines` to `prep_ReceiptByDelivery`. Sort by invoice, BOL, product, line_no, line id; within each invoice/BOL/product group add a cumulative billed-gallon column. Compare it with received gallons plus `MAX(QtyFloorGal,QtyPct*received_gal)`. Attribute only newly crossed excess to the invoice line. | invoice_line_id |
| 04 unit mismatch | For one delivery/product, compare raw billed quantity with raw received quantity **and** compare converted gallons. Flag when raw numbers nearly match, units differ, and converted gap exceeds quantity tolerance. Do not flag correctly converted LB/GAL records. | invoice_line_id |
| 05 digit/scale candidate | Group posted receipts per shipment/product; compare converted receipt gallons to a complete manifest converted to gallons. Review ratios near 10 or 0.1 only for single-receipt deliveries. Separately merge completed loads to aircraft and review loads over 1.5× capacity. This is a plausibility screen, not proof of a typo. | receipt_id or load_id |
| 06 price vs contract | Determine each delivery's physical receipt date and single PO context. If `fixed_price=1`, use the PO price; otherwise filter contract-price rows whose effective dates enclose that receipt date. Convert governing price to the billed unit. Flag absolute per-unit differences over `PricePerUnit`. Count every excluded ambiguous or missing-price line separately. | invoice_line_id |
| 07 date order | Compare receipt date with shipment ship date, posted timestamp with physical receipt timestamp, and payment date with invoice date. Use date-only comparison when one side lacks time. Pooled load availability belongs to check 11. | receipt_id or payment_id |
| 08 manifests | Left merge noncancelled shipments to manifests. Flag missing rows, blank/null required fields, and exact shortened `PO-YYYY-NNN` references as a separate truncated-reference class. Keep BOL and manifest id in the review table. | shipment_id |
| 09 orphaned loads | Add normalized tail `Text.Remove(Text.Upper(Text.Trim([aircraft_tail])),{"-"," "})` to both loads and aircraft; **left anti** merge active loads to aircraft. Keep the raw tail for review. | load_id |
| 10 bad status | Append entity id, entity type, status-domain, and raw status from POs, shipments, receipts, loads, invoices, aircraft. Left anti merge to `src_status_codes` on domain+exact raw code. Power Query text comparison can differ by connector/culture; verify that `paid`, `PAID ` and `PAID` remain distinct. | source record id |
| 11 running balance | Union count anchors, accepted receipts, adjustments, and completed loads as signed concentrate-gallon events. Partition by base/product and the latest physical count; sort timestamp, event priority, id. Add a cumulative sum and flag the first completed load crossing below -5 gal in each episode. Create a second scenario including nonstandard-status movements and list those movements separately. | load_id |
| 12 monthly roll-forward | For each adjacent physical-count pair, independently group posted receipts, completed loads, and adjustments in `(opening_at,closing_at]`; merge those three **grouped** tables to the period table. Expected = opening+receipts-loads+adjustments; tolerance = `RollPct*(receipts+loads)`. Also show counts/volume of nonstandard-status movements. | closing count_id |

For checks 03 and 11, Power Query's Group By > **All Rows**, followed by an
index within each sorted nested table, is the useful analogue of SQL window
functions. An Excel-only fallback for a small group is `SUMIFS` over a stable
sort key, but verify that no two lines share an order key before using it.

## Formula and pivot checks

Use an Excel table `tReceipt` with the merged product density. A row formula is:

```excel
=IF([@uom]="GAL",[@qty_received],IF([@uom]="LB",[@qty_received]/[@lb_per_gal],NA()))
```

For a unique shipment/product key table, `XLOOKUP` is appropriate **after**
Power Query has grouped receipts to one row per key:

```excel
=XLOOKUP([@shipment_product_key],tReceiptGroup[shipment_product_key],tReceiptGroup[posted_conc_gal],0)
```

Do not `XLOOKUP` a raw one-to-many receipt table: it returns only the first
receipt and misses legitimate split deliveries. Build a pivot by base/month
and rule with distinct record counts, *not* a sum of quantities or a sum of
all rule exposures. Make a second pivot for coverage (`evaluated`, `excluded`,
`status review`) so exclusions are visible alongside findings.

## Reconciliation checkpoints

These are current read-only SQL candidate counts for this synthetic snapshot,
not targets to force the Excel model to hit. A different count requires a
record-id comparison, not a threshold change.

| Rule | Candidate rows |
|---|---:|
| 01 no PO | 11 |
| 02 duplicate invoice | 12 |
| 03 billed > received | 28 |
| 04 unit label | 8 |
| 05 digit/capacity | 15 |
| 06 price | 29 |
| 07 date order | 4 |
| 08 manifest | 28 |
| 09 orphan load | 11 |
| 10 invalid status | 12 |
| 11 negative balance | 10, plus 5 status-review movements |
| 12 monthly variance | 32, plus 3 status-only periods |

The price check evaluates 764 of 766 scoped invoice lines; two lack a posted
receipt. These are *coverage* facts, not a license to label the other two as
price-compliant. Do not add dollar exposure across rules: the same transaction
can appear in several checks. Use separate paid-cash, potential-overbill, and
unquantified-review categories in any manager-facing summary.

## Explain-back test

Before calling the Excel half complete, explain without notes: why a left
merge preserves an invoice with no receipt; why grouping precedes merging;
why one delivered gallon can never be attributed to a particular later load
in pooled inventory; why the $0.01 tolerance acts differently on LB and GAL
pricing; and how an `XLOOKUP` on raw receipts misses split deliveries.
