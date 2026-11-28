-- Superseded draft: INNER JOIN to posted receipts hid invoices with no posted receipt.
-- One row per invoice + BOL + product whose billed concentrate gallons exceed
-- the posted receipt quantity beyond the approved quantity tolerance.
-- Unmatched BOL/product references are left to the reference-quality check.
-- Duplicate invoices are checked separately; this tests each invoice's bill.

WITH receipt_totals AS (
    SELECT
        r.shipment_id,
        r.product_id,
        COUNT(*) AS receipt_count,
        MIN(r.uom) AS first_receipt_uom,
        MAX(r.uom) AS last_receipt_uom,
        SUM(r.qty_received) AS raw_receipt_qty,
        SUM(CASE
            WHEN r.uom = 'GAL' THEN r.qty_received
            WHEN r.uom = 'LB' THEN r.qty_received / p.lb_per_gal
        END) AS received_conc_gal
    FROM receipts AS r
    JOIN products AS p ON p.product_id = r.product_id
    WHERE r.status_code = 'POSTED'
      AND r.uom IN ('GAL', 'LB')
    GROUP BY r.shipment_id, r.product_id
),
billed_totals AS (
    SELECT
        i.invoice_id,
        i.supplier_id,
        l.bol_number_ref,
        l.product_id,
        COUNT(*) AS invoice_line_count,
        MIN(l.uom) AS first_billed_uom,
        MAX(l.uom) AS last_billed_uom,
        SUM(l.qty_billed) AS raw_billed_qty,
        SUM(CASE
            WHEN l.uom = 'GAL' THEN l.qty_billed
            WHEN l.uom = 'LB' THEN l.qty_billed / p.lb_per_gal
        END) AS billed_conc_gal,
        SUM(l.line_amount) AS billed_amount
    FROM invoices AS i
    JOIN invoice_lines AS l ON l.invoice_id = i.invoice_id
    JOIN products AS p ON p.product_id = l.product_id
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
      AND l.uom IN ('GAL', 'LB')
      AND l.bol_number_ref IS NOT NULL
    GROUP BY i.invoice_id, i.supplier_id, l.bol_number_ref, l.product_id
),
compared AS (
    SELECT
        b.invoice_id,
        b.supplier_id,
        sh.dest_base_id AS base_id,
        b.bol_number_ref,
        b.product_id,
        b.invoice_line_count,
        r.receipt_count,
        b.first_billed_uom,
        b.last_billed_uom,
        b.raw_billed_qty,
        r.first_receipt_uom,
        r.last_receipt_uom,
        r.raw_receipt_qty,
        b.billed_conc_gal,
        r.received_conc_gal,
        b.billed_amount,
        CASE WHEN 0.005 * r.received_conc_gal > 5
             THEN 0.005 * r.received_conc_gal ELSE 5 END AS tolerance_gal
    FROM billed_totals AS b
    JOIN shipments AS sh
      ON sh.bol_number = b.bol_number_ref
     AND sh.supplier_id = b.supplier_id
    JOIN receipt_totals AS r
      ON r.shipment_id = sh.shipment_id
     AND r.product_id = b.product_id
)
SELECT
    c.invoice_id,
    c.bol_number_ref,
    p.product_code,
    c.base_id,
    c.invoice_line_count,
    c.receipt_count,
    CASE WHEN c.first_billed_uom = c.last_billed_uom
         THEN c.first_billed_uom ELSE 'MIXED' END AS billed_uom,
    CASE WHEN c.first_receipt_uom = c.last_receipt_uom
         THEN c.first_receipt_uom ELSE 'MIXED' END AS receipt_uom,
    ROUND(c.billed_conc_gal, 2) AS billed_conc_gal,
    ROUND(c.received_conc_gal, 2) AS received_conc_gal,
    ROUND(c.billed_conc_gal - c.received_conc_gal, 2) AS excess_conc_gal,
    ROUND(c.tolerance_gal, 2) AS tolerance_gal,
    ROUND((c.billed_conc_gal - c.received_conc_gal)
          * c.billed_amount / NULLIF(c.billed_conc_gal, 0), 2)
        AS estimated_excess_billed_amount,
    CASE
        WHEN c.first_billed_uom = c.last_billed_uom
         AND c.first_receipt_uom = c.last_receipt_uom
         AND c.first_billed_uom <> c.first_receipt_uom
         AND ABS(c.raw_billed_qty - c.raw_receipt_qty)
             <= CASE WHEN 0.005 * c.raw_receipt_qty > 5
                     THEN 0.005 * c.raw_receipt_qty ELSE 5 END
        THEN 'CHECK_UNIT_LABEL'
        ELSE 'QTY_GAP'
    END AS review_class
FROM compared AS c
JOIN products AS p ON p.product_id = c.product_id
WHERE c.billed_conc_gal - c.received_conc_gal > c.tolerance_gal
ORDER BY estimated_excess_billed_amount DESC, c.invoice_id;
