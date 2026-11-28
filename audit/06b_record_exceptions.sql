-- Generated from 06_price_vs_contract.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'PRICE_VS_CONTRACT','Price differs from governing contract',2,'Invoice unit price exceeds approved tolerance from receipt-date contract or fixed-price PO.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='PRICE_VS_CONTRACT');

WITH candidates AS (
-- Compare each invoice line with the price governing its physical receipt.
-- Fixed-price PO lines override the receipt-date contract schedule.
-- Prices are converted to the invoice line's unit before applying the
-- approved +/- $0.01 per invoiced unit review threshold.
-- Ambiguous receipt/PO or overlapping contract matches are excluded for
-- separate reference-quality review, not assigned an arbitrary price.

WITH receipt_context AS (
    SELECT
        r.shipment_id,
        r.product_id,
        MIN(r.received_at) AS first_received_at,
        MAX(r.received_at) AS last_received_at,
        MIN(r.po_line_id) AS po_line_id,
        COUNT(*) AS receipt_count,
        COUNT(r.po_line_id) AS linked_po_count,
        COUNT(DISTINCT r.po_line_id) AS distinct_po_lines
    FROM receipts AS r
    WHERE r.status_code = 'POSTED'
    GROUP BY r.shipment_id, r.product_id
),
price_matches AS (
    SELECT
        l.invoice_line_id,
        i.invoice_id,
        i.supplier_id,
        sh.dest_base_id AS base_id,
        l.bol_number_ref,
        l.product_id,
        l.qty_billed,
        l.uom AS billed_uom,
        l.unit_price AS billed_unit_price,
        l.line_amount,
        rc.first_received_at,
        rc.last_received_at,
        po.fixed_price,
        po.unit_price AS po_unit_price,
        po.uom AS po_uom,
        cp.contract_price_id,
        cp.unit_price AS contract_unit_price,
        cp.price_uom AS contract_uom,
        p.lb_per_gal,
        COUNT(cp.contract_price_id) OVER (
            PARTITION BY l.invoice_line_id
        ) AS contract_match_count
    FROM invoice_lines AS l
    JOIN invoices AS i ON i.invoice_id = l.invoice_id
    JOIN products AS p ON p.product_id = l.product_id
    JOIN shipments AS sh
      ON sh.bol_number = l.bol_number_ref
     AND sh.supplier_id = i.supplier_id
    JOIN receipt_context AS rc
      ON rc.shipment_id = sh.shipment_id
     AND rc.product_id = l.product_id
    LEFT JOIN po_lines AS po ON po.po_line_id = rc.po_line_id
    LEFT JOIN contract_prices AS cp
      ON cp.supplier_id = i.supplier_id
     AND cp.product_id = l.product_id
     AND cp.effective_from <= SUBSTR(rc.first_received_at, 1, 10)
     AND (cp.effective_to IS NULL
          OR cp.effective_to >= SUBSTR(rc.first_received_at, 1, 10))
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
      AND l.uom IN ('GAL', 'LB')
      AND SUBSTR(rc.first_received_at, 1, 10)
          = SUBSTR(rc.last_received_at, 1, 10)
      AND rc.distinct_po_lines <= 1
      AND rc.linked_po_count IN (0, rc.receipt_count)
),
normalized_prices AS (
    SELECT
        pm.*,
        CASE
            WHEN pm.fixed_price = 1 THEN
                pm.po_unit_price * CASE WHEN pm.po_uom = 'LB'
                    THEN pm.lb_per_gal ELSE 1 END
            ELSE
                pm.contract_unit_price * CASE WHEN pm.contract_uom = 'LB'
                    THEN pm.lb_per_gal ELSE 1 END
        END AS expected_price_per_conc_gal
    FROM price_matches AS pm
    WHERE (pm.fixed_price = 1 AND pm.contract_match_count <= 1)
       OR (COALESCE(pm.fixed_price, 0) <> 1
           AND pm.contract_match_count = 1)
),
compared AS (
    SELECT
        np.*,
        np.expected_price_per_conc_gal
          / CASE WHEN np.billed_uom = 'LB' THEN np.lb_per_gal ELSE 1 END
            AS expected_price_per_billed_unit
    FROM normalized_prices AS np
)
SELECT
    c.invoice_line_id,
    c.invoice_id,
    c.base_id,
    c.bol_number_ref,
    p.product_code,
    SUBSTR(c.first_received_at, 1, 10) AS receipt_date,
    CASE WHEN c.fixed_price = 1 THEN 'FIXED_PO' ELSE 'CONTRACT' END
        AS price_source,
    c.billed_uom,
    c.qty_billed,
    ROUND(c.billed_unit_price, 4) AS billed_unit_price,
    ROUND(c.expected_price_per_billed_unit, 4) AS expected_unit_price,
    ROUND(c.billed_unit_price - c.expected_price_per_billed_unit, 4)
        AS unit_price_variance,
    ROUND((c.billed_unit_price - c.expected_price_per_billed_unit)
          * c.qty_billed, 2) AS signed_dollar_impact,
    ROUND(0.01 * c.qty_billed, 2) AS tolerance_dollars,
    CASE
        WHEN c.billed_uom = 'LB'
         AND ABS(c.billed_unit_price - c.expected_price_per_conc_gal) <= 0.01
        THEN 'CHECK_UNIT_PRICE_BASIS'
        WHEN c.billed_uom = 'GAL'
         AND ABS(c.billed_unit_price
                 - c.expected_price_per_conc_gal / c.lb_per_gal) <= 0.01
        THEN 'CHECK_UNIT_PRICE_BASIS'
        ELSE 'PRICE_VARIANCE'
    END AS review_class
FROM compared AS c
JOIN products AS p ON p.product_id = c.product_id
WHERE ABS(c.billed_unit_price - c.expected_price_per_billed_unit) > 0.01
ORDER BY ABS((c.billed_unit_price - c.expected_price_per_billed_unit)
             * c.qty_billed) DESC, c.invoice_line_id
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
       CASE WHEN c.review_class='PRICE_VARIANCE' THEN MAX(0,c.signed_dollar_impact) END,'class='||c.review_class||'; billed unit='||c.billed_unit_price||'; expected unit='||c.expected_unit_price||'; signed impact='||c.signed_dollar_impact,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='PRICE_VS_CONTRACT'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='INVOICE_LINE'
      AND e.entity_id=c.invoice_line_id
  );
