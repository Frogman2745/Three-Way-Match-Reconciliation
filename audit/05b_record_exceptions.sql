-- Generated from 05_off_by_digit.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'DIGIT_QTY_REVIEW','Implausible quantity scale',2,'Receipt-to-manifest decimal shift candidate or load exceeding aircraft capacity; not proof of a typo.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='DIGIT_QTY_REVIEW');

WITH candidates AS (
-- Two independent plausibility screens. Ratios near 10 or 0.1 identify
-- decimal-shift candidates, not proof of a transcription error.
WITH receipt_total AS (
 SELECT r.shipment_id,r.product_id,
        MIN(r.receipt_id) AS receipt_id,
        COUNT(*) AS receipt_count,
        SUM(CASE WHEN r.uom='GAL' THEN r.qty_received
                 WHEN r.uom='LB' THEN r.qty_received/p.lb_per_gal END) AS received_gal
 FROM receipts r JOIN products p ON p.product_id=r.product_id
 WHERE r.status_code='POSTED'
 GROUP BY r.shipment_id,r.product_id
), delivery AS (
 SELECT rt.receipt_id,rt.receipt_count,s.dest_base_id AS base_id,
        s.supplier_id,m.manifest_id,rt.received_gal,
        CASE WHEN m.declared_uom='GAL' THEN m.declared_qty
             WHEN m.declared_uom='LB' THEN m.declared_qty/p.lb_per_gal
        END AS declared_gal
 FROM receipt_total rt JOIN shipments s ON s.shipment_id=rt.shipment_id
 JOIN manifests m ON m.shipment_id=s.shipment_id
 JOIN products p ON p.product_id=rt.product_id
 WHERE m.product_code_ref=p.product_code
)
SELECT 'RECEIPT' AS entity_type,receipt_id AS entity_id,base_id,supplier_id,
       'RECEIPT_VS_MANIFEST_RATIO' AS review_class,
       ROUND(received_gal,2) AS observed_gal,
       ROUND(declared_gal,2) AS reference_gal,
       manifest_id AS reference_id
FROM delivery
WHERE declared_gal>0 AND received_gal>0 AND receipt_count=1
  AND (received_gal/declared_gal BETWEEN 9.8 AND 10.2
    OR received_gal/declared_gal BETWEEN 0.098 AND 0.102)
UNION ALL
SELECT 'LOAD',l.load_id,l.base_id,NULL,'LOAD_OVER_CAPACITY',
       ROUND(l.mixed_gal_loaded,2),a.max_load_mixed_gal,a.aircraft_id
FROM loading_records l JOIN aircraft a
  ON UPPER(TRIM(l.aircraft_tail))=UPPER(TRIM(a.tail_number))
WHERE l.status_code='COMPLETED'
  AND l.mixed_gal_loaded>a.max_load_mixed_gal*1.5
ORDER BY entity_type,entity_id
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY c.entity_type,c.entity_id
             ORDER BY c.entity_id
           ) AS recording_rank
    FROM candidates c
    WHERE 1=1
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,c.entity_type,c.entity_id,c.base_id,
       c.supplier_id,CURRENT_TIMESTAMP,er.default_severity,
       NULL,'class='||c.review_class||'; observed='||c.observed_gal||'; reference='||c.reference_gal||'; reference id='||c.reference_id,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='DIGIT_QTY_REVIEW'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type=c.entity_type
      AND e.entity_id=c.entity_id
  );
