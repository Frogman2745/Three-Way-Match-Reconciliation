# 06 — Power BI Specification and Build Guide

**You build the report; this document is the blueprint.** Everything here was checked against the exported data. The value each card should show (no slicers) is in `data/powerbi/_expected_values.csv` and in §4. If your report shows a different number, stop and find out why before going on.

**Data path (Option A):** `python tools/export_powerbi.py` → `data/powerbi/*.csv` → Power Query. Nothing to install besides Power BI Desktop.

---

## 1. What the report answers

| Page | Question | Audience |
|---|---|---|
| 1. Executive summary | How clean is our purchase-to-pay and inventory record, and what money is at stake? | Manager |
| 2. Exception drill-down | Which records, which rules, and what exactly is wrong with each one? | Analyst / AP reviewer |
| 3. Inventory reconciliation | Which base-months don't reconcile, and by how much? | Base managers |
| 4. Data quality | How trustworthy are the records themselves? | Data steward |
| 5. Audit validation *(synthetic only)* | How accurate was the audit against the answer key? | You, in an interview |

---

## 2. Data model (star schema)

```mermaid
erDiagram
    dim_date ||--o{ fact_exception : "event_date (active)"
    dim_date ||--o{ fact_exception : "detected_date (INACTIVE)"
    dim_date ||--o{ fact_invoice_line : invoice_date
    dim_date ||--o{ fact_inventory_period : period_month
    dim_date ||--o{ fact_population : period_month
    dim_base ||--o{ fact_exception : base_id
    dim_base ||--o{ fact_invoice_line : base_id
    dim_base ||--o{ fact_inventory_period : base_id
    dim_base ||--o{ fact_population : base_id
    dim_product ||--o{ fact_exception : product_id
    dim_product ||--o{ fact_invoice_line : product_id
    dim_product ||--o{ fact_inventory_period : product_id
    dim_product ||--o{ fact_population : product_id
    dim_supplier ||--o{ fact_exception : supplier_id
    dim_supplier ||--o{ fact_invoice_line : supplier_id
    dim_supplier ||--o{ fact_population : supplier_id
    dim_rule ||--o{ fact_exception : rule_code
    dim_rule ||--o{ fact_population : rule_code
```

### Tables and grain

| Table | Grain (one row = …) | Rows | Notes |
|---|---|---:|---|
| `fact_exception` | one exception (one rule × one record) | 200 | Resolution log and validation columns are merged in by Power Query. |
| `fact_population` | rule × base × supplier × product × month: **records tested** | 1,763 | Denominator for the exception rate. Without it, "exception rate" has nothing to divide by. |
| `fact_invoice_line` | one invoice line | 771 | Denominator and numerator for **match rate**. Credit-memo lines are kept but excluded by the measure. |
| `fact_inventory_period` | one base × product × count-to-count period | 131 | Every period, not just flagged ones. |
| `dim_date` | one calendar day | built in M | 2025-01-01 → 2026-12-31 |
| `dim_base`, `dim_product`, `dim_supplier` | one base / product / supplier | 6 / 3 / 4 | |
| `dim_rule` | one audit rule | 12 | Adds `rule_family`, `written_by`, `exposure_basis`. |
| `dq_status_values` | source table × raw status value | 24 | **Standalone** (no relationships). Feeds the data-quality page only. |

### Design decisions you must be able to defend

1. **`fact_invoice_line` is not related to `fact_exception`.** One line can have several exceptions, so relating them is many-to-many. That forces bi-directional filtering, which silently inflates numbers. The export pre-computes `match_status` on each line instead.
2. **The exception rate needs its own denominator table.** "200 exceptions" means nothing alone. `fact_population` counts what each rule examined, by the same dimensions, so the rate stays correct under any slicer.
3. **Two dates on `fact_exception`.** `event_date` (when the problem happened) is the active relationship. `detected_date` (when the audit flagged it) is inactive and switched on inside one measure with `USERELATIONSHIP`. The gap between the two dates is the **detection lag**.
4. **Supplier is blank for loads, counts and aircraft.** A supplier slicer therefore removes inventory exceptions from view. That's correct (loads aren't supplier transactions), but say so on the page.
5. **Exposure is never one number.** `dim_rule[exposure_basis]` says what each rule's dollars mean: cash already paid, an estimated overbill, or a price variance. The report shows each basis separately.

---

## 3. Power Query (M) — step by step

### 3.1 Parameter and loader function (do these first)

**Home → Manage Parameters → New:** name `DataFolder`, type Text, value
`<project folder>\data\powerbi\` *(keep the trailing backslash)*.

**New Source → Blank Query**, rename it `fnLoadCsv`, open the Advanced Editor:

```m
(fileName as text) as table =>
let
    Source   = Csv.Document(File.Contents(DataFolder & fileName),
                            [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // CSV blanks arrive as "" text; make them real nulls before typing
    Nulls    = Table.ReplaceValue(Promoted, "", null, Replacer.ReplaceValue, Table.ColumnNames(Promoted))
in
    Nulls
```

*Why a function:* nine tables share the same three steps. If the folder moves, you change one parameter, not nine queries.

### 3.2 Dimensions

Each is a Blank Query calling the function, then typing. Example, `dim_base`:

```m
let
    Source = fnLoadCsv("dim_base.csv"),
    Typed  = Table.TransformColumnTypes(Source,
        {{"base_id", Int64.Type}, {"base_code", type text}, {"base_name", type text}, {"region", type text}}, "en-US")
in
    Typed
```

Do the same for:
- `dim_product`: `lb_per_gal` and `water_gal_per_conc_gal` are `type number`.
- `dim_supplier`: `payment_terms_days` is `Int64.Type`.
- `dim_rule`: `default_severity` is `Int64.Type`; everything else is text.

Always pass `"en-US"` as the culture. The ISO dates in these files (`2026-05-17`) then parse the same way on any Windows locale.

### 3.3 `dim_date` (built, not imported)

```m
let
    StartDate  = #date(2025, 1, 1),
    EndDate    = #date(2026, 12, 31),
    Dates      = List.Dates(StartDate, Duration.Days(EndDate - StartDate) + 1, #duration(1, 0, 0, 0)),
    AsTable    = Table.FromList(Dates, Splitter.SplitByNothing(), {"Date"}),
    Typed      = Table.TransformColumnTypes(AsTable, {{"Date", type date}}),
    Year       = Table.AddColumn(Typed, "Year", each Date.Year([Date]), Int64.Type),
    MonthStart = Table.AddColumn(Year, "MonthStart", each Date.StartOfMonth([Date]), type date),
    Month      = Table.AddColumn(MonthStart, "Month", each Date.ToText([Date], "MMM yyyy", "en-US"), type text),
    Season     = Table.AddColumn(Month, "Season",
                   each if Date.Month([Date]) >= 6 and Date.Month([Date]) <= 10
                        then "Fire season (Jun-Oct)" else "Off season", type text)
in
    Season
```

After loading: select `dim_date` → **Table tools → Mark as date table** (column `Date`). Select the `Month` column → **Sort by column → MonthStart**, or "Jan 2026" will sort before "Oct 2025".

### 3.4 `fact_exception` (two merges: the important query)

First create two staging queries and **disable load** on both (right-click → uncheck *Enable load*).

`stg_resolution_log`:
```m
let
    Source  = fnLoadCsv("exception_resolution_log.csv"),
    Typed   = Table.TransformColumnTypes(Source,
        {{"exception_id", Int64.Type}, {"review_status", type text},
         {"resolved_date", type date}, {"resolution_note", type text}}, "en-US"),
    // If you ever log the same exception twice, keep only the latest entry.
    // Without this, the merge below would DUPLICATE the exception row (fan-out).
    Sorted  = Table.Buffer(Table.Sort(Typed, {{"resolved_date", Order.Descending}})),
    Latest  = Table.Distinct(Sorted, {"exception_id"})
in
    Latest
```

`stg_validation`:
```m
let
    Source = fnLoadCsv("validation_finding.csv"),
    Typed  = Table.TransformColumnTypes(Source,
        {{"exception_id", Int64.Type}, {"classification", type text}, {"is_true_positive", Int64.Type},
         {"matched_error_types", type text}}, "en-US"),
    Keep   = Table.SelectColumns(Typed, {"exception_id", "classification", "is_true_positive", "matched_error_types"})
in
    Keep
```

`fact_exception`:
```m
let
    Source    = fnLoadCsv("fact_exception.csv"),
    Typed     = Table.TransformColumnTypes(Source,
        {{"exception_id", Int64.Type}, {"rule_code", type text}, {"entity_type", type text},
         {"entity_id", Int64.Type}, {"record_key", type text}, {"base_id", Int64.Type},
         {"supplier_id", Int64.Type}, {"product_id", Int64.Type}, {"event_date", type date},
         {"detected_date", type date}, {"severity", Int64.Type}, {"dollar_exposure", Currency.Type},
         {"status_code", type text}, {"detail", type text}}, "en-US"),
    WithLog   = Table.NestedJoin(Typed, {"exception_id"}, stg_resolution_log, {"exception_id"},
                                 "log", JoinKind.LeftOuter),
    LogCols   = Table.ExpandTableColumn(WithLog, "log",
                                        {"review_status", "resolved_date", "resolution_note"}),
    Current   = Table.AddColumn(LogCols, "current_status",
                                each if [review_status] = null then [status_code] else [review_status], type text),
    WithValid = Table.NestedJoin(Current, {"exception_id"}, stg_validation, {"exception_id"},
                                 "val", JoinKind.LeftOuter),
    ValidCols = Table.ExpandTableColumn(WithValid, "val",
                                        {"classification", "is_true_positive", "matched_error_types"})
in
    ValidCols
```

*Why a Left Outer join:* every exception must survive the merge, including those with no log entry yet (all 200 today). An Inner join would drop every unreviewed exception, which is the same mistake as the INNER JOIN in the first draft of `audit/03`.

### 3.5 Other facts

| Query | Types |
|---|---|
| `fact_population` | `rule_code` text; `base_id`, `supplier_id`, `product_id`, `records_tested` Int64; `period_month` date |
| `fact_invoice_line` | ids Int64; `invoice_type`, `invoice_status`, `match_status` text; `invoice_date` date; `billed_conc_gal`, `received_conc_gal` number; `billed_amount` Currency; `line_exception`, `duplicate_exception`, `no_po_exception` Int64 |
| `fact_inventory_period` | ids Int64; `period_month` date; every `*_gal` column number; `flagged` Int64 |
| `dq_status_values` | `source_table`, `raw_value_bracketed`, `raw_value` text; `is_valid`, `records` Int64 |

Do **not** trim or upper-case `raw_value` in Power Query. Its odd spellings are the finding. `raw_value_bracketed` makes a trailing space visible on the page (`[PAID ]`).

### 3.6 Close & Apply, then check row counts

In **Data view**, the row counts must be: fact_exception **200**, fact_population **1,763**, fact_invoice_line **771**, fact_inventory_period **131**, dim_date **730**. A larger `fact_exception` means a merge fanned out.

---

## 4. Relationships (Model view)

| From (one side) | To (many side) | Cardinality | Cross-filter | Active |
|---|---|---|---|---|
| `dim_date[Date]` | `fact_exception[event_date]` | 1 : * | Single | **Yes** |
| `dim_date[Date]` | `fact_exception[detected_date]` | 1 : * | Single | **No** |
| `dim_date[Date]` | `fact_invoice_line[invoice_date]` | 1 : * | Single | Yes |
| `dim_date[Date]` | `fact_inventory_period[period_month]` | 1 : * | Single | Yes |
| `dim_date[Date]` | `fact_population[period_month]` | 1 : * | Single | Yes |
| `dim_base[base_id]` | each fact's `base_id` (4 facts) | 1 : * | Single | Yes |
| `dim_product[product_id]` | each fact's `product_id` (4 facts) | 1 : * | Single | Yes |
| `dim_supplier[supplier_id]` | `fact_exception`, `fact_invoice_line`, `fact_population` | 1 : * | Single | Yes |
| `dim_rule[rule_code]` | `fact_exception`, `fact_population` | 1 : * | Single | Yes |

Power BI's autodetect will guess some of these. Delete any relationship it creates *between two facts*, and any marked "Both."

---

## 5. DAX measures

Create a blank table to hold measures: **Home → Enter data**, name it `_Measures`, load it, then delete its dummy column once a measure exists. Put every measure there.

Each measure below has two parts. **Filter context** says, in plain English, which rows the measure sees. **Check** is the value it must show with no slicers.

### 5.1 Exceptions

```dax
Exceptions = COUNTROWS ( fact_exception )
```
**Filter context:** counts the exception rows left after every slicer and visual filter has passed through the dimensions to `fact_exception`. On a bar per rule, each bar sees only that rule's rows. **Check:** 200.

```dax
Flagged Records = DISTINCTCOUNT ( fact_exception[record_key] )
```
**Filter context:** same rows as `[Exceptions]`, but a record flagged by two rules counts once. **Check:** 191. *(9 records are flagged by more than one rule.)*

```dax
Records Tested = SUM ( fact_population[records_tested] )
```
**Filter context:** `fact_population` is filtered by the *same* dimensions as `fact_exception`. A "base = KVB" slicer therefore narrows both numerator and denominator to KVB. **Check:** 43,020.

```dax
Exception Rate = DIVIDE ( [Exceptions], [Records Tested] )
```
**Filter context:** both inputs evaluate in the current context, then divide. This is a *test-level* rate: failed tests per test performed. One record examined by three rules counts as three tests. `DIVIDE` returns blank instead of an error when nothing was tested. **Check:** 0.46%.

```dax
Open Exceptions =
CALCULATE ( [Exceptions], fact_exception[current_status] = "OPEN" )
```
**Filter context:** `CALCULATE` *adds* a filter, `current_status = "OPEN"`, on top of whatever slicers are active. It doesn't replace them. **Check:** 200 until you log reviews.

```dax
% of Exceptions =
DIVIDE ( [Exceptions], CALCULATE ( [Exceptions], ALL ( dim_rule ) ) )
```
**Filter context:** the denominator removes *only* the rule filter with `ALL ( dim_rule )`, while keeping base, date and supplier filters. In a table by rule, each row shows its share of all exceptions *under the current slicers*. **Check:** the column sums to 100%.

### 5.2 Exposure (three bases, never one total)

```dax
Exposure (per record) =
SUMX (
    VALUES ( fact_exception[record_key] ),
    CALCULATE ( MAX ( fact_exception[dollar_exposure] ) )
)
```
**Filter context:** `VALUES` gives the distinct records visible in the current context. For each one, `CALCULATE` performs a **context transition**: the current `record_key` becomes a filter, so `MAX` sees only that record's exceptions. Then `SUMX` adds the per-record maximums. If two rules ever put dollars on the same record, it's counted once, not twice. **Check:** 372,936.14 today, which equals the plain sum because no record currently carries dollars under two rules. Don't put this measure on a card by itself. Use the three below.

```dax
Cash Paid on Suspected Duplicates =
CALCULATE ( [Exposure (per record)], dim_rule[exposure_basis] = "Cash already paid" )
```
```dax
Estimated Overbill =
CALCULATE ( [Exposure (per record)], dim_rule[exposure_basis] = "Estimated overbill (cause unverified)" )
```
```dax
Price Variance =
CALCULATE ( [Exposure (per record)], dim_rule[exposure_basis] = "Price variance x quantity" )
```
**Filter context:** each adds a filter on `dim_rule[exposure_basis]`. That filter flows to `fact_exception` through the `rule_code` relationship, *then* the per-record logic runs. **Checks:** $104,301.25 · $255,993.89 · $12,641.00.

> **Caption to put under the Estimated Overbill card:** *About 22% of this figure ($56,082) traces to receiving-record errors, not vendor billing (see the scoring report, §8). Verify the cause before disputing an invoice.*

### 5.3 Timing

```dax
Avg Detection Lag (days) =
AVERAGEX (
    fact_exception,
    DATEDIFF ( fact_exception[event_date], fact_exception[detected_date], DAY )
)
```
**Filter context:** `AVERAGEX` walks each visible exception row (a *row context*), computes its lag, then averages. A plain `AVERAGE` can't do this, because it averages a column and can't calculate per row. **Check:** 246.8 days. On a manager's page, that number is an argument for continuous monitoring instead of an annual audit.

```dax
Resolved Exceptions =
CALCULATE ( [Exceptions], NOT ISBLANK ( fact_exception[resolved_date] ) )
```
```dax
Avg Days to Resolve =
AVERAGEX (
    FILTER ( fact_exception, NOT ISBLANK ( fact_exception[resolved_date] ) ),
    DATEDIFF ( fact_exception[detected_date], fact_exception[resolved_date], DAY )
)
```
```dax
Days to Resolve (card) =
IF (
    ISBLANK ( [Avg Days to Resolve] ),
    "No exceptions resolved yet",
    FORMAT ( [Avg Days to Resolve], "0.0" ) & " days"
)
```
**Filter context:** `FILTER` keeps only the visible rows that have a resolution date, and the average runs over those. **Check:** blank, so the card reads "No exceptions resolved yet", until you add rows to `exception_resolution_log.csv` and refresh. Showing an honest "none yet" beats faking a KPI.

```dax
Exceptions by Detection Date =
CALCULATE ( [Exceptions], USERELATIONSHIP ( dim_date[Date], fact_exception[detected_date] ) )
```
**Filter context:** for this measure only, the date filter travels through the *inactive* `detected_date` relationship instead of `event_date`. On a monthly axis, `[Exceptions]` shows when problems happened, and this shows when the audit found them. Every exception lands in October 2026. **Check:** 200 in Oct 2026, 0 in every other month.

### 5.4 Three-way match rate

```dax
Invoice Lines =
CALCULATE ( COUNTROWS ( fact_invoice_line ), fact_invoice_line[invoice_type] = "INVOICE" )
```
```dax
Matched Lines =
CALCULATE ( [Invoice Lines], fact_invoice_line[match_status] = "Matched" )
```
```dax
Match Rate = DIVIDE ( [Matched Lines], [Invoice Lines] )
```
**Filter context:** credit-memo lines are excluded by the filter inside `[Invoice Lines]`, and `[Matched Lines]` adds one more filter on top. A line is "Matched" only if it has no quantity, price, unit, duplicate or no-PO exception. **Checks:** 766 · 686 · 89.56%.

```dax
Billed $ =
CALCULATE ( SUM ( fact_invoice_line[billed_amount] ), fact_invoice_line[invoice_type] = "INVOICE" )
```
```dax
Match Rate ($) =
DIVIDE ( CALCULATE ( [Billed $], fact_invoice_line[match_status] = "Matched" ), [Billed $] )
```
**Filter context:** the same idea, weighted by dollars. **Check:** 88.10%. Dollar-weighted is *lower* than line-weighted (89.56%), so the exceptions sit on larger-than-average bills. Say that out loud in an interview.

### 5.5 Inventory reconciliation

*Each line below is its own measure: create them one at a time (New measure → paste one line).*

```dax
Inventory Periods = COUNTROWS ( fact_inventory_period )
Periods Flagged = CALCULATE ( [Inventory Periods], fact_inventory_period[flagged] = 1 )
Net Variance (gal) = SUM ( fact_inventory_period[variance_gal] )
Absolute Variance (gal) =
SUMX ( fact_inventory_period, ABS ( fact_inventory_period[variance_gal] ) )
Throughput (gal) =
SUM ( fact_inventory_period[received_gal] ) + SUM ( fact_inventory_period[loaded_gal] )
Variance % of Throughput = DIVIDE ( [Absolute Variance (gal)], [Throughput (gal)] )
```
**Filter context:** these work on the periods visible under the slicers. **The point to understand is `SUMX(ABS)` vs `ABS(SUM)`.** A +500 shortage and a −500 overage *net* to zero, which hides both. Summing absolute values per period keeps them visible. **Checks:** 131 · 32 · −153,492.88 · 259,068.76.

### 5.6 Data quality

*One measure per line, as above.*

```dax
Status Records = SUM ( dq_status_values[records] )
Invalid Status Records = CALCULATE ( [Status Records], dq_status_values[is_valid] = 0 )
Status Validity % = 1 - DIVIDE ( [Invalid Status Records], [Status Records] )
```
**Filter context:** `dq_status_values` has no relationships, so dimension slicers do **not** affect these measures. Put them on the data-quality page only, and say so in a subtitle.

### 5.7 Audit validation (page 5 only)

*One measure per line.*

```dax
Confirmed Findings = CALCULATE ( [Exceptions], fact_exception[is_true_positive] = 1 )
Validated Precision = DIVIDE ( [Confirmed Findings], [Exceptions] )
```
**Filter context:** these use the scoring results merged into `fact_exception`. **Check:** 192 · 96.0%. Filter by `dim_rule[written_by]` to show 100% / 100% / 95.5% for Human / AI-assisted / AI-generated.

---

## 6. Page layouts

Canvas 16:9. Same slicer strip on pages 1–3, top right: **Date (Month)**, **Base**, **Supplier**, **Rule family**. Turn on **View → Sync slicers** so a selection follows you between pages.

### Page 1 — Executive summary
| Area | Visual | Fields |
|---|---|---|
| Top row, 6 cards | Card | `Match Rate` · `Match Rate ($)` · `Exception Rate` · `Open Exceptions` · `Avg Detection Lag (days)` · `Days to Resolve (card)` |
| Second row, 3 cards | Card | `Cash Paid on Suspected Duplicates` · `Estimated Overbill` (with the caption above) · `Price Variance` |
| Left middle | Clustered bar | Axis `dim_rule[rule_name]`, values `Exceptions`, sorted descending; tooltip `% of Exceptions`, `Exception Rate` |
| Right middle | Line chart | Axis `dim_date[Month]`, values `Exceptions` and `Exceptions by Detection Date` |
| Bottom | Table | Top 10 records by `Exposure (per record)`: `record_key`, `rule_name`, `dim_base[base_code]`, `dim_supplier[supplier_name]`, `detail`, `Exposure (per record)`. Use a Top N filter: 10 by `Exposure (per record)`. |

### Page 2 — Exception drill-down
| Area | Visual | Fields |
|---|---|---|
| Left | Matrix | Rows `rule_family` → `rule_name` → `record_key`; values `Exceptions`, `Exposure (per record)`; turn on +/- icons |
| Right | Table | `exception_id`, `record_key`, `event_date`, `severity`, `current_status`, `detail` |
| Bottom | Bar | `Flagged Records` by `dim_base[base_code]` |

Add a **drill-through**: on this page, drag `fact_exception[record_key]` into the *Drill-through* well. Right-clicking a record anywhere then lets you jump here filtered to that record.

### Page 3 — Inventory reconciliation
| Area | Visual | Fields |
|---|---|---|
| Top | Cards | `Inventory Periods` · `Periods Flagged` · `Absolute Variance (gal)` · `Variance % of Throughput` |
| Middle | Matrix (heat map) | Rows `dim_base[base_code]` + `dim_product[product_code]`, columns `dim_date[Month]`, values `Net Variance (gal)`. **Conditional formatting → background color → diverging** (red negative, white 0, blue positive) |
| Bottom | Table | All `fact_inventory_period` columns, filtered to `flagged = 1` |

### Page 4 — Data quality
| Area | Visual | Fields |
|---|---|---|
| Top | Cards | `Status Validity %`, `Invalid Status Records`; plus `Exceptions` filtered to rule family "Data quality" |
| Left | Table | `dq_status_values`: `source_table`, `raw_value_bracketed`, `is_valid`, `records`. Conditional formatting: red when `is_valid = 0` |
| Right | Bar | `Exception Rate` by `rule_name`, page-filtered to rule family "Data quality" |
| Text box | | *"Status codes are shown raw on purpose. `[PAID ]` with a trailing space is a defect we report, not one we clean silently."* |

### Page 5 — Audit validation (synthetic data only)
| Area | Visual | Fields |
|---|---|---|
| Cards | Card | `Exceptions`, `Confirmed Findings`, `Validated Precision` |
| Bar | Clustered bar | `Validated Precision` by `dim_rule[written_by]` |
| Table | Table | `classification`, `rule_name`, `record_key`, `matched_error_types`, filtered to `is_true_positive = 0` (the 8 false positives) |
| Text box | | *"Ground truth exists only because this dataset is synthetic. Recall (84%) comes from the scoring report, since it can't be computed from flagged rows alone. Rules marked AI-generated were written by an AI assistant and validated here."* |

---

## 7. Build guide (in order)

1. In a terminal: `python tools/export_powerbi.py`. Confirm it prints the expected values table.
2. Open Power BI Desktop → **Blank report** → save as `powerbi/ThreeWayMatch.pbix` in the project folder.
3. **Transform data** → create the `DataFolder` parameter and `fnLoadCsv` (§3.1).
4. Create the four dimension queries and `dim_date` (§3.2–3.3).
5. Create `stg_resolution_log` and `stg_validation` and **disable their load**. Then create `fact_exception` (§3.4).
6. Create the other four fact queries (§3.5). **Close & Apply.**
7. **Data view:** check the row counts (§3.6). Fix any mismatch before continuing.
8. Mark `dim_date` as the date table; sort `Month` by `MonthStart`.
9. **Model view:** build the relationships exactly as in §4. Delete anything autodetect created that isn't in the table. Then select the `detected_date` relationship and untick **Make this relationship active**.
10. Create `_Measures` and every measure in §5. After each group, put the measures on a temporary card or table and compare against the **Check** values.
11. Build pages 1–5 (§6). Format percentages as `0.0%` and dollars as `$#,0`.
12. Set up drill-through (page 2) and sync slicers.
13. **Test:** click Base = TMP on page 1. `Match Rate`, `Exception Rate` and the top-10 table should all change, and `Status Validity %` on page 4 should **not** change. If it does, a relationship to `dq_status_values` was created by mistake.
14. **Test the log:** add one row to `exception_resolution_log.csv`: `180,FALSE_POSITIVE,2026-10-15,Gauge noise within count precision`. Refresh. `Open Exceptions` should go from 200 to 199 and `Days to Resolve (card)` should read "1.0 days". Remove the row afterwards, unless you intend it as a real review.
15. Save, then take the screenshots in §8.

---

## 8. What to send me for review (Instruction 6 sign-off)

1. Screenshots: **Model view** (all relationships visible), and pages **1–5**.
2. Screenshot of a table visual with every measure in §5 and no slicers, so I can compare it against the expected values.
3. **In your own words, without this document open,** explain the filter context of:
   - `Exception Rate`: what happens to the numerator *and* the denominator under a base slicer;
   - `Exposure (per record)`: what the context transition does, and when it would differ from a plain `SUM`;
   - `% of Exceptions`: what `ALL ( dim_rule )` removes, and what it keeps;
   - `Exceptions by Detection Date`: why the relationship is inactive and what `USERELATIONSHIP` changes;
   - `Absolute Variance (gal)`: why `SUMX ( ABS )` instead of `ABS ( SUM )`;
   - `Status Validity %`: why a base slicer doesn't move it, and whether that's a bug.

---

## 9. Known limitations

- **Exposure figures carry the audit's limitations** (scoring report §8). "Estimated overbill" includes about $56k of agency receiving errors, and the no-PO deliveries ($65,935.50 true) carry no dollars because `01b` recorded none.
- **Days to resolve** stays empty until real reviews are logged. That is deliberate.
- **The exception rate is a test-level rate.** A record examined by three rules is three tests.
- Supplier slicers remove load, count and aircraft exceptions, which have no supplier.
- The data is synthetic, and page 5 exists only because of that.
