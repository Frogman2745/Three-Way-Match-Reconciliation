-- Generated from 04_units_mismatch.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'UNIT_LABEL_MISMATCH','Suspected invoice unit label mismatch',2,'Raw billed and received quantities agree but different units yield a material converted difference.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='UNIT_LABEL_MISMATCH');

WITH candidates AS (
-- Same delivery, different unit label, implausibly equal raw numbers.
-- A legitimate GAL/LB conversion is not an exception.
WITH receipt_total AS (
 SELECT r.shipment_id,r.product_id,
        MIN(r.uom) AS min_uom,MAX(r.uom) AS max_uom,
        SUM(r.qty_received) AS raw_qty,
        SUM(CASE WHEN r.uom='LB' THEN r.qty_received/p.lb_per_gal
                 WHEN r.uom='GAL' THEN r.qty_received END) AS conc_gal
 FROM receipts r JOIN products p ON p.product_id=r.product_id
 WHERE r.status_code='POSTED'
 GROUP BY r.shipment_id,r.product_id
), lines AS (
 SELECT l.invoice_line_id,l.invoice_id,i.supplier_id,l.bol_number_ref,
        l.product_id,l.qty_billed,l.uom,l.line_amount,
        CASE WHEN l.uom='LB' THEN l.qty_billed/p.lb_per_gal
             WHEN l.uom='GAL' THEN l.qty_billed END AS billed_gal
 FROM invoice_lines l JOIN invoices i ON i.invoice_id=l.invoice_id
 JOIN products p ON p.product_id=l.product_id
 WHERE i.invoice_type='INVOICE' AND i.status_code<>'VOID'
), matched AS (
 SELECT l.*,s.dest_base_id,rt.min_uom,rt.max_uom,rt.raw_qty,rt.conc_gal,
        MAX(5,0.005*rt.conc_gal) AS tolerance_gal
 FROM lines l JOIN shipments s
   ON s.supplier_id=l.supplier_id AND s.bol_number=l.bol_number_ref
 JOIN receipt_total rt ON rt.shipment_id=s.shipment_id
                      AND rt.product_id=l.product_id
)
SELECT invoice_line_id,invoice_id,supplier_id,dest_base_id AS base_id,
       bol_number_ref,qty_billed,uom AS billed_uom,min_uom AS receipt_uom,
       ROUND(raw_qty,2) AS raw_received_qty,
       ROUND(billed_gal,2) AS billed_conc_gal,
       ROUND(conc_gal,2) AS received_conc_gal,
       ROUND(line_amount,2) AS billed_line_amount
FROM matched
WHERE min_uom=max_uom AND uom<>min_uom
  AND ABS(qty_billed-raw_qty)<=MAX(5,0.005*raw_qty)
  AND ABS(billed_gal-conc_gal)>tolerance_gal
ORDER BY invoice_line_id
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
       c.supplier_id,CURRENT_TIMESTAMP,er.default_severity,
       NULL,'BOL='||c.bol_number_ref||'; billed='||c.qty_billed||' '||c.billed_uom||'; received='||c.raw_received_qty||' '||c.receipt_uom,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='UNIT_LABEL_MISMATCH'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='INVOICE_LINE'
      AND e.entity_id=c.invoice_line_id
  );
