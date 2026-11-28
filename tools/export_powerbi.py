"""Export the star schema for Power BI as CSV files (Option A: no ODBC driver needed).

    python tools/export_powerbi.py

Reads data/raw/retardant_ops.audit_frozen.db (the scored, frozen audit) and writes
data/powerbi/*.csv. Re-run it whenever the audit changes, then Refresh in Power BI.

Also writes data/powerbi/_expected_values.csv: the value every KPI card should show
with no slicers applied, computed here independently of DAX. If your report disagrees,
one of the two is wrong - find out which.
"""
import csv
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "raw" / "retardant_ops.audit_frozen.db"
OUT = ROOT / "data" / "powerbi"
SCORING = ROOT / "scoring" / "finding_classification.csv"

RULES = {  # rule_code: (family, written_by, exposure_basis, entity types the rule examines)
    "REC_NO_PO": ("Three-way match", "Human", "Not quantified", ["RECEIPT"]),
    "DUP_INVOICE": ("Three-way match", "AI-assisted", "Cash already paid", ["INVOICE"]),
    "BILLED_GT_RECEIVED": ("Three-way match", "AI-generated", "Estimated overbill (cause unverified)", ["INVOICE_LINE"]),
    "PRICE_VS_CONTRACT": ("Three-way match", "AI-generated", "Price variance x quantity", ["INVOICE_LINE"]),
    "UNIT_LABEL_MISMATCH": ("Three-way match", "AI-generated", "Not quantified", ["INVOICE_LINE"]),
    "DIGIT_QTY_REVIEW": ("Inventory", "AI-generated", "Not quantified", ["RECEIPT", "LOAD"]),
    "NEGATIVE_STOCK": ("Inventory", "AI-generated", "Not quantified", ["LOAD"]),
    "ROLL_FORWARD_GAP": ("Inventory", "AI-generated", "Not quantified", ["INVENTORY_COUNT"]),
    "MANIFEST_INCOMPLETE": ("Data quality", "AI-generated", "Not quantified", ["SHIPMENT"]),
    "ORPHAN_LOAD_TAIL": ("Data quality", "AI-generated", "Not quantified", ["LOAD"]),
    "INVALID_STATUS": ("Data quality", "AI-generated", "Not quantified",
                       ["PURCHASE_ORDER", "SHIPMENT", "RECEIPT", "LOAD", "INVOICE", "AIRCRAFT"]),
    "DATE_ORDER_REVIEW": ("Data quality", "AI-generated", "Not quantified", ["RECEIPT", "PAYMENT"]),
}
THREE_WAY_LINE_RULES = ("BILLED_GT_RECEIVED", "PRICE_VS_CONTRACT", "UNIT_LABEL_MISMATCH")

# One row per auditable record, with the dimensions every fact needs.
# Supplier is NULL where it does not apply (loads, counts, aircraft).
RECORDS_SQL = """
WITH line_ctx AS (
    SELECT l.invoice_id, MIN(s.dest_base_id) AS base_id, MIN(l.product_id) AS product_id
    FROM invoice_lines l LEFT JOIN shipments s ON s.bol_number = l.bol_number_ref
    GROUP BY l.invoice_id
),
shp_product AS (
    SELECT s.shipment_id,
           COALESCE((SELECT MIN(r.product_id) FROM receipts r WHERE r.shipment_id = s.shipment_id),
                    (SELECT p.product_id FROM manifests m JOIN products p ON p.product_code = m.product_code_ref
                     WHERE m.shipment_id = s.shipment_id)) AS product_id
    FROM shipments s
)
SELECT 'RECEIPT' AS entity_type, r.receipt_id AS entity_id, r.base_id,
       COALESCE(s.supplier_id, po.supplier_id) AS supplier_id, r.product_id,
       substr(r.received_at, 1, 10) AS event_date
FROM receipts r
LEFT JOIN shipments s ON s.shipment_id = r.shipment_id
LEFT JOIN po_lines pl ON pl.po_line_id = r.po_line_id
LEFT JOIN purchase_orders po ON po.po_id = pl.po_id
UNION ALL
SELECT 'INVOICE_LINE', l.invoice_line_id, s.dest_base_id, i.supplier_id, l.product_id, i.invoice_date
FROM invoice_lines l JOIN invoices i ON i.invoice_id = l.invoice_id
LEFT JOIN shipments s ON s.bol_number = l.bol_number_ref
UNION ALL
SELECT 'INVOICE', i.invoice_id, c.base_id, i.supplier_id, c.product_id, i.invoice_date
FROM invoices i LEFT JOIN line_ctx c ON c.invoice_id = i.invoice_id
UNION ALL
SELECT 'PAYMENT', p.payment_id, c.base_id, i.supplier_id, c.product_id, p.payment_date
FROM payments p JOIN invoices i ON i.invoice_id = p.invoice_id
LEFT JOIN line_ctx c ON c.invoice_id = i.invoice_id
UNION ALL
SELECT 'SHIPMENT', s.shipment_id, s.dest_base_id, s.supplier_id, sp.product_id, s.ship_date
FROM shipments s JOIN shp_product sp ON sp.shipment_id = s.shipment_id
UNION ALL
SELECT 'LOAD', l.load_id, l.base_id, NULL, l.product_id, substr(l.loaded_at, 1, 10)
FROM loading_records l
UNION ALL
SELECT 'INVENTORY_COUNT', c.count_id, c.base_id, NULL, c.product_id, substr(c.counted_at, 1, 10)
FROM inventory_counts c
UNION ALL
SELECT 'PURCHASE_ORDER', po.po_id, po.ship_to_base_id, po.supplier_id,
       (SELECT MIN(product_id) FROM po_lines WHERE po_id = po.po_id), po.order_date
FROM purchase_orders po
UNION ALL
SELECT 'AIRCRAFT', a.aircraft_id, NULL, NULL, NULL, substr(a.status_updated_at, 1, 10)
FROM aircraft a
"""

# Every count-to-count period, same logic as audit/12 but without the WHERE filter.
INVENTORY_SQL = """
WITH ordered AS (
    SELECT c.count_id, c.base_id, c.product_id, c.counted_at, c.qty_conc_gal,
           LAG(c.counted_at) OVER w AS opening_at, LAG(c.qty_conc_gal) OVER w AS opening_gal
    FROM inventory_counts c
    WINDOW w AS (PARTITION BY c.base_id, c.product_id ORDER BY c.counted_at, c.count_id)
),
periods AS (SELECT * FROM ordered WHERE opening_at IS NOT NULL)
SELECT q.count_id AS closing_count_id, q.base_id, q.product_id,
       substr(q.counted_at, 1, 7) || '-01' AS period_month,
       q.opening_gal,
       COALESCE((SELECT SUM(CASE WHEN r.uom = 'GAL' THEN r.qty_received ELSE r.qty_received / p.lb_per_gal END)
                 FROM receipts r WHERE r.base_id = q.base_id AND r.product_id = q.product_id
                   AND r.status_code = 'POSTED' AND r.received_at > q.opening_at AND r.received_at <= q.counted_at), 0)
           AS received_gal,
       COALESCE((SELECT SUM(l.mixed_gal_loaded / (1 + p.water_gal_per_conc_gal))
                 FROM loading_records l WHERE l.base_id = q.base_id AND l.product_id = q.product_id
                   AND l.status_code = 'COMPLETED' AND l.loaded_at > q.opening_at AND l.loaded_at <= q.counted_at), 0)
           AS loaded_gal,
       COALESCE((SELECT SUM(a.qty_conc_gal) FROM inventory_adjustments a
                 WHERE a.base_id = q.base_id AND a.product_id = q.product_id
                   AND a.adjusted_at > q.opening_at AND a.adjusted_at <= q.counted_at), 0) AS adjustment_gal,
       q.qty_conc_gal AS actual_closing_gal
FROM periods q JOIN products p ON p.product_id = q.product_id
"""


def rows(con, sql, params=()):
    cur = con.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return cols, [list(r) for r in cur.fetchall()]


def write(name, cols, data):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(data)
    print(f"  {name:<34} {len(data):>6} rows")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("CREATE TEMP TABLE rec AS " + RECORDS_SQL)
    print(f"Writing star schema to {OUT}")

    # ---------------------------------------------------------------- dimensions
    write("dim_base.csv", *rows(con, "SELECT base_id, base_code, base_name, region FROM bases"))
    write("dim_product.csv", *rows(con, "SELECT product_id, product_code, product_name, lb_per_gal, "
                                        "water_gal_per_conc_gal FROM products"))
    write("dim_supplier.csv", *rows(con, "SELECT supplier_id, supplier_code, supplier_name, payment_terms_days "
                                         "FROM suppliers"))
    _, rule_rows = rows(con, "SELECT rule_code, rule_name, default_severity, description FROM exception_rules")
    write("dim_rule.csv", ["rule_code", "rule_name", "default_severity", "description", "rule_family",
                           "written_by", "exposure_basis"],
          [r + list(RULES[r[0]][:3]) for r in rule_rows])

    # ---------------------------------------------------------------- fact_exception
    cols, exc = rows(con, """
        SELECT e.exception_id, e.rule_code, e.entity_type, e.entity_id,
               e.entity_type || '-' || e.entity_id AS record_key,
               rec.base_id, rec.supplier_id, rec.product_id, rec.event_date,
               substr(e.detected_at, 1, 10) AS detected_date, e.severity,
               e.dollar_exposure, e.status_code, e.detail
        FROM exceptions e
        LEFT JOIN rec ON rec.entity_type = e.entity_type AND rec.entity_id = e.entity_id
        ORDER BY e.exception_id""")
    assert all(r[8] for r in exc), "every exception must resolve to a record with an event date"
    write("fact_exception.csv", cols, exc)

    # ---------------------------------------------------------------- fact_population (exception-rate denominator)
    pop = []
    for rule, (_, _, _, etypes) in RULES.items():
        if rule == "ROLL_FORWARD_GAP":      # opening counts are not tested periods
            sql = """SELECT base_id, supplier_id, product_id, substr(event_date,1,7) || '-01', COUNT(*)
                     FROM rec WHERE entity_type = 'INVENTORY_COUNT' AND entity_id IN
                       (SELECT count_id FROM inventory_counts c WHERE EXISTS
                         (SELECT 1 FROM inventory_counts o WHERE o.base_id = c.base_id AND o.product_id = c.product_id
                            AND o.counted_at < c.counted_at))
                     GROUP BY 1, 2, 3, 4"""
            params = ()
        else:
            sql = f"""SELECT base_id, supplier_id, product_id, substr(event_date,1,7) || '-01', COUNT(*)
                      FROM rec WHERE entity_type IN ({','.join('?' * len(etypes))}) GROUP BY 1, 2, 3, 4"""
            params = etypes
        pop += [[rule] + list(r) for r in con.execute(sql, params)]
    write("fact_population.csv", ["rule_code", "base_id", "supplier_id", "product_id", "period_month",
                                  "records_tested"], pop)

    # ---------------------------------------------------------------- fact_invoice_line (match rate)
    rules_sql = ",".join(f"'{r}'" for r in THREE_WAY_LINE_RULES)
    cols, lines = rows(con, f"""
        SELECT l.invoice_line_id, l.invoice_id, i.invoice_type, i.status_code AS invoice_status,
               i.supplier_id, s.dest_base_id AS base_id, l.product_id, i.invoice_date,
               CASE WHEN l.uom = 'GAL' THEN l.qty_billed ELSE l.qty_billed / p.lb_per_gal END AS billed_conc_gal,
               (SELECT SUM(CASE WHEN r.uom = 'GAL' THEN r.qty_received ELSE r.qty_received / p.lb_per_gal END)
                FROM receipts r WHERE r.shipment_id = s.shipment_id AND r.product_id = l.product_id
                  AND r.status_code = 'POSTED') AS received_conc_gal,
               l.line_amount AS billed_amount,
               EXISTS (SELECT 1 FROM exceptions e WHERE e.entity_type = 'INVOICE_LINE'
                         AND e.entity_id = l.invoice_line_id AND e.rule_code IN ({rules_sql})) AS line_exception,
               EXISTS (SELECT 1 FROM exceptions e WHERE e.entity_type = 'INVOICE' AND e.entity_id = l.invoice_id
                         AND e.rule_code = 'DUP_INVOICE') AS duplicate_exception,
               EXISTS (SELECT 1 FROM receipts r JOIN exceptions e ON e.entity_type = 'RECEIPT'
                         AND e.entity_id = r.receipt_id AND e.rule_code = 'REC_NO_PO'
                       WHERE r.shipment_id = s.shipment_id) AS no_po_exception
        FROM invoice_lines l
        JOIN invoices i ON i.invoice_id = l.invoice_id
        JOIN products p ON p.product_id = l.product_id
        LEFT JOIN shipments s ON s.bol_number = l.bol_number_ref
        ORDER BY l.invoice_line_id""")
    cols.append("match_status")
    for r in lines:
        r.append("Exception" if (r[11] or r[12] or r[13]) else "Matched")
    write("fact_invoice_line.csv", cols, lines)

    # ---------------------------------------------------------------- fact_inventory_period
    cols, inv = rows(con, INVENTORY_SQL)
    flagged = {r[0] for r in con.execute(
        "SELECT entity_id FROM exceptions WHERE rule_code = 'ROLL_FORWARD_GAP' AND entity_type = 'INVENTORY_COUNT'")}
    cols += ["expected_closing_gal", "variance_gal", "tolerance_gal", "flagged"]
    for r in inv:
        opening, received, loaded, adj, actual = r[4], r[5], r[6], r[7], r[8]
        expected = opening + received - loaded + adj
        r += [round(expected, 2), round(actual - expected, 2), round(0.01 * (received + loaded), 2),
              int(r[0] in flagged)]
        r[5], r[6], r[7] = round(received, 2), round(loaded, 2), round(adj, 2)
    write("fact_inventory_period.csv", cols, inv)

    # ---------------------------------------------------------------- data-quality detail: raw status values
    write("dq_status_values.csv", *rows(con, """
        WITH v AS (
            SELECT 'PO' AS status_entity, 'purchase_orders' AS source_table, status_code FROM purchase_orders
            UNION ALL SELECT 'SHIPMENT', 'shipments', status_code FROM shipments
            UNION ALL SELECT 'RECEIPT', 'receipts', status_code FROM receipts
            UNION ALL SELECT 'LOAD', 'loading_records', status_code FROM loading_records
            UNION ALL SELECT 'INVOICE', 'invoices', status_code FROM invoices
            UNION ALL SELECT 'AIRCRAFT', 'aircraft', status_code FROM aircraft)
        SELECT v.source_table, '[' || v.status_code || ']' AS raw_value_bracketed, v.status_code AS raw_value,
               EXISTS (SELECT 1 FROM status_codes s WHERE s.entity_name = v.status_entity
                         AND s.status_code = v.status_code) AS is_valid,
               COUNT(*) AS records
        FROM v GROUP BY v.source_table, v.status_code ORDER BY v.source_table, records DESC"""))

    # ---------------------------------------------------------------- resolution log (you fill this in)
    log = OUT / "exception_resolution_log.csv"
    if not log.exists():
        write("exception_resolution_log.csv",
              ["exception_id", "review_status", "resolved_date", "resolution_note"], [])
    else:
        print("  exception_resolution_log.csv        kept (your edits are never overwritten)")

    # ---------------------------------------------------------------- optional validation page (synthetic only)
    if SCORING.exists():
        with open(SCORING, encoding="utf-8") as f:
            sc = list(csv.DictReader(f))
        write("validation_finding.csv", ["exception_id", "classification", "is_true_positive",
                                         "matched_error_types", "written_by"],
              [[s["exception_id"], s["classification"], int(s["classification"].startswith("TP")),
                s["matched_error_types"], s["provenance"]] for s in sc])

    # ---------------------------------------------------------------- expected KPI values (no slicers)
    inv_lines = [r for r in lines if r[2] == "INVOICE"]
    matched = [r for r in inv_lines if r[-1] == "Matched"]
    by_record = {}
    for e in exc:
        by_record[e[4]] = max(by_record.get(e[4], 0.0), e[11] or 0.0)
    detect_lag = [ (sqlite_days(e[9]) - sqlite_days(e[8])) for e in exc]
    pop_total = sum(p[-1] for p in pop)
    expected = [
        ("Exceptions", len(exc)),
        ("Flagged Records", len(by_record)),
        ("Records Tested", pop_total),
        ("Exception Rate", round(len(exc) / pop_total, 4)),
        ("Invoice Lines", len(inv_lines)),
        ("Matched Lines", len(matched)),
        ("Match Rate (lines)", round(len(matched) / len(inv_lines), 4)),
        ("Match Rate ($)", round(sum(r[10] for r in matched) / sum(r[10] for r in inv_lines), 4)),
        ("Exposure (per record, no double count)", round(sum(by_record.values()), 2)),
        ("Exposure (naive SUM across rules - do not report)", round(sum(e[11] or 0 for e in exc), 2)),
        ("Open Exceptions", sum(1 for e in exc if e[12] == "OPEN")),
        ("Avg Detection Lag (days)", round(sum(detect_lag) / len(detect_lag), 1)),
        ("Inventory Periods", len(inv)),
        ("Periods Flagged", sum(r[-1] for r in inv)),
        ("Net Inventory Variance (gal)", round(sum(r[-3] for r in inv), 2)),
    ]
    write("_expected_values.csv", ["measure", "expected_value_no_slicers"], expected)
    print()
    for k, v in expected:
        print(f"  {k:<50} {v:>14,}")


def sqlite_days(d):
    import datetime as dt
    return dt.date.fromisoformat(d).toordinal()


if __name__ == "__main__":
    main()
