-- Coverage ledger for the price screen. One row per invoice line first;
-- classify every exclusion instead of silently dropping it.
WITH receipt_context AS (
    SELECT r.shipment_id, r.product_id,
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
shipment_keys AS (
    SELECT supplier_id, bol_number,
           COUNT(*) AS shipment_count,
           MIN(shipment_id) AS shipment_id
    FROM shipments
    GROUP BY supplier_id, bol_number
),
line_context AS (
    SELECT l.invoice_line_id, i.supplier_id, l.product_id, l.uom,
           sk.shipment_count, rc.first_received_at,
           rc.last_received_at, rc.receipt_count,
           rc.linked_po_count, rc.distinct_po_lines,
           po.fixed_price,
           (SELECT COUNT(*) FROM contract_prices AS cp
            WHERE cp.supplier_id = i.supplier_id
              AND cp.product_id = l.product_id
              AND cp.effective_from <= SUBSTR(rc.first_received_at, 1, 10)
              AND (cp.effective_to IS NULL
                   OR cp.effective_to >= SUBSTR(rc.first_received_at, 1, 10)))
              AS contract_match_count
    FROM invoice_lines AS l
    JOIN invoices AS i ON i.invoice_id = l.invoice_id
    LEFT JOIN shipment_keys AS sk
      ON sk.supplier_id = i.supplier_id
     AND sk.bol_number = l.bol_number_ref
    LEFT JOIN receipt_context AS rc
      ON sk.shipment_count = 1
     AND rc.shipment_id = sk.shipment_id
     AND rc.product_id = l.product_id
    LEFT JOIN po_lines AS po ON po.po_line_id = rc.po_line_id
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
),
classified AS (
    SELECT invoice_line_id,
           CASE
             WHEN uom NOT IN ('GAL', 'LB') THEN 'UNSUPPORTED_BILLED_UOM'
             WHEN shipment_count IS NULL THEN 'NO_SHIPMENT_MATCH'
             WHEN shipment_count <> 1 THEN 'AMBIGUOUS_BOL'
             WHEN first_received_at IS NULL THEN 'NO_POSTED_RECEIPT'
             WHEN SUBSTR(first_received_at, 1, 10)
                  <> SUBSTR(last_received_at, 1, 10)
                  THEN 'MULTI_DAY_RECEIPTS'
             WHEN distinct_po_lines > 1
               OR linked_po_count NOT IN (0, receipt_count)
                  THEN 'AMBIGUOUS_PO_CONTEXT'
             WHEN fixed_price = 1 AND contract_match_count > 1
                  THEN 'OVERLAPPING_CONTRACTS_FIXED_PO'
             WHEN COALESCE(fixed_price, 0) <> 1
               AND contract_match_count = 0 THEN 'NO_CONTRACT_PRICE'
             WHEN COALESCE(fixed_price, 0) <> 1
               AND contract_match_count > 1 THEN 'OVERLAPPING_CONTRACTS'
             ELSE 'EVALUATED_BY_06'
           END AS coverage_class
    FROM line_context
)
SELECT coverage_class, COUNT(*) AS invoice_lines
FROM classified
GROUP BY coverage_class
ORDER BY invoice_lines DESC, coverage_class;
