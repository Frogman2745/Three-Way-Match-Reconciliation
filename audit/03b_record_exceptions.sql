-- Generated from 03_billed_gt_received.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'BILLED_GT_RECEIVED','Billed quantity exceeds accepted receipt',2,'Invoice line crosses the received quantity threshold; missing or nonstandard receipts require review.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='BILLED_GT_RECEIVED');

WITH candidates AS (
-- Three-way quantity screen, at invoice_line_id grain.
-- Start from billed lines so an absent posted receipt remains visible.
-- A missing posted receipt screens as zero accepted quantity, but the
-- review_class distinguishes missing records from nonstandard statuses.
-- Multiple lines on one invoice/BOL/product use cumulative billed gallons;
-- only lines that cross the allowed quantity are returned.

WITH shipments_by_bol AS (
    SELECT
        supplier_id,
        bol_number,
        COUNT(*) AS shipment_matches,
        MIN(shipment_id) AS shipment_id,
        MIN(dest_base_id) AS base_id
    FROM shipments
    GROUP BY supplier_id, bol_number
),
receipt_totals AS (
    SELECT
        r.shipment_id,
        r.product_id,
        COUNT(*) AS all_receipt_count,
        SUM(CASE WHEN r.status_code = 'POSTED' THEN 1 ELSE 0 END)
            AS posted_receipt_count,
        SUM(CASE WHEN r.status_code NOT IN ('POSTED', 'REVERSED')
                 THEN 1 ELSE 0 END) AS nonstandard_status_count,
        SUM(CASE
            WHEN r.status_code = 'POSTED' AND r.uom = 'GAL'
                THEN r.qty_received
            WHEN r.status_code = 'POSTED' AND r.uom = 'LB'
                THEN r.qty_received / p.lb_per_gal
            ELSE 0 END) AS received_conc_gal,
        MIN(CASE WHEN r.status_code = 'POSTED' THEN r.uom END)
            AS first_posted_uom,
        MAX(CASE WHEN r.status_code = 'POSTED' THEN r.uom END)
            AS last_posted_uom,
        SUM(CASE WHEN r.status_code = 'POSTED'
                 THEN r.qty_received ELSE 0 END) AS raw_posted_qty
    FROM receipts AS r
    JOIN products AS p ON p.product_id = r.product_id
    GROUP BY r.shipment_id, r.product_id
),
billed_lines AS (
    SELECT
        l.invoice_line_id,
        l.invoice_id,
        i.supplier_id,
        l.line_no,
        l.bol_number_ref,
        l.product_id,
        l.qty_billed,
        l.uom AS billed_uom,
        l.line_amount,
        CASE WHEN l.uom = 'GAL' THEN l.qty_billed
             WHEN l.uom = 'LB' THEN l.qty_billed / p.lb_per_gal END
            AS billed_conc_gal
    FROM invoice_lines AS l
    JOIN invoices AS i ON i.invoice_id = l.invoice_id
    JOIN products AS p ON p.product_id = l.product_id
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
      AND l.uom IN ('GAL', 'LB')
),
matched AS (
    SELECT
        b.*,
        sh.shipment_matches,
        CASE WHEN sh.shipment_matches = 1 THEN sh.base_id END AS base_id,
        COALESCE(rt.all_receipt_count, 0) AS all_receipt_count,
        COALESCE(rt.posted_receipt_count, 0) AS posted_receipt_count,
        COALESCE(rt.nonstandard_status_count, 0) AS nonstandard_status_count,
        COALESCE(rt.received_conc_gal, 0) AS received_conc_gal,
        rt.first_posted_uom,
        rt.last_posted_uom,
        COALESCE(rt.raw_posted_qty, 0) AS raw_posted_qty
    FROM billed_lines AS b
    LEFT JOIN shipments_by_bol AS sh
      ON sh.supplier_id = b.supplier_id
     AND sh.bol_number = b.bol_number_ref
    LEFT JOIN receipt_totals AS rt
      ON sh.shipment_matches = 1
     AND rt.shipment_id = sh.shipment_id
     AND rt.product_id = b.product_id
),
running_bill AS (
    SELECT
        m.*,
        SUM(m.billed_conc_gal) OVER (
            PARTITION BY m.invoice_id, m.bol_number_ref, m.product_id
            ORDER BY m.line_no, m.invoice_line_id
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_billed_conc_gal,
        SUM(m.billed_conc_gal) OVER (
            PARTITION BY m.invoice_id, m.bol_number_ref, m.product_id
        ) AS group_billed_conc_gal
    FROM matched AS m
),
assessed AS (
    SELECT
        rb.*,
        CASE
            WHEN rb.posted_receipt_count = 0 THEN 0
            WHEN 0.005 * rb.received_conc_gal > 5
                THEN 0.005 * rb.received_conc_gal
            ELSE 5
        END AS tolerance_gal
    FROM running_bill AS rb
),
line_excess AS (
    SELECT
        a.*,
        CASE
            WHEN a.cumulative_billed_conc_gal
                 > a.received_conc_gal + a.tolerance_gal
            THEN a.cumulative_billed_conc_gal
                 - a.received_conc_gal - a.tolerance_gal
            ELSE 0 END
        - CASE
            WHEN a.cumulative_billed_conc_gal - a.billed_conc_gal
                 > a.received_conc_gal + a.tolerance_gal
            THEN a.cumulative_billed_conc_gal - a.billed_conc_gal
                 - a.received_conc_gal - a.tolerance_gal
            ELSE 0 END AS excess_on_this_line_gal
    FROM assessed AS a
)
SELECT
    x.invoice_line_id,
    x.invoice_id,
    x.bol_number_ref,
    p.product_code,
    x.base_id,
    x.billed_uom,
    x.qty_billed,
    ROUND(x.billed_conc_gal, 2) AS line_billed_conc_gal,
    ROUND(x.group_billed_conc_gal, 2) AS invoice_delivery_billed_conc_gal,
    x.all_receipt_count,
    x.posted_receipt_count,
    x.nonstandard_status_count,
    ROUND(x.received_conc_gal, 2) AS posted_received_conc_gal,
    ROUND(x.tolerance_gal, 2) AS tolerance_gal,
    ROUND(x.excess_on_this_line_gal, 2) AS excess_on_this_line_gal,
    x.line_amount AS billed_line_amount,
    CASE
        WHEN x.shipment_matches IS NULL THEN 'NO_SHIPMENT_MATCH'
        WHEN x.shipment_matches <> 1 THEN 'AMBIGUOUS_BOL'
        WHEN x.posted_receipt_count = 0
         AND x.nonstandard_status_count > 0
            THEN 'NONSTANDARD_RECEIPT_STATUS'
        WHEN x.posted_receipt_count = 0
         AND x.all_receipt_count > 0
            THEN 'NO_ACCEPTED_RECEIPT'
        WHEN x.posted_receipt_count = 0 THEN 'NO_RECEIPT_RECORD'
        WHEN x.first_posted_uom = x.last_posted_uom
         AND x.billed_uom <> x.first_posted_uom
         AND ABS(x.qty_billed - x.raw_posted_qty)
             <= CASE WHEN 0.005 * x.raw_posted_qty > 5
                     THEN 0.005 * x.raw_posted_qty ELSE 5 END
            THEN 'CHECK_UNIT_LABEL'
        ELSE 'QTY_GAP'
    END AS review_class
FROM line_excess AS x
JOIN products AS p ON p.product_id = x.product_id
WHERE x.shipment_matches IS NULL
   OR x.shipment_matches <> 1
   OR x.posted_receipt_count = 0
   OR x.excess_on_this_line_gal > 0
ORDER BY x.invoice_id, x.invoice_line_id
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY 'INVOICE_LINE',c.invoice_line_id
             ORDER BY c.invoice_line_id
           ) AS recording_rank
    FROM candidates c
    WHERE 1=1
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,'INVOICE_LINE',c.invoice_line_id,c.base_id,
       (SELECT i.supplier_id FROM invoices i WHERE i.invoice_id=c.invoice_id),CURRENT_TIMESTAMP,er.default_severity,
       CASE WHEN c.review_class='QTY_GAP' AND c.line_billed_conc_gal>0 THEN ROUND(c.billed_line_amount*c.excess_on_this_line_gal/c.line_billed_conc_gal,2) END,'class='||c.review_class||'; invoice='||c.invoice_id||'; BOL='||COALESCE(c.bol_number_ref,'?')||'; excess gal='||c.excess_on_this_line_gal,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='BILLED_GT_RECEIVED'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='INVOICE_LINE'
      AND e.entity_id=c.invoice_line_id
  );
