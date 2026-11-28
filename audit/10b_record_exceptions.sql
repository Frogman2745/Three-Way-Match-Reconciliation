-- Generated from 10_bad_status.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'INVALID_STATUS','Unrecognized raw status code',3,'Raw case-sensitive status has no exact reference-table match.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='INVALID_STATUS');

WITH candidates AS (
-- Raw codes are tested exactly; do not UPPER/TRIM away the defect.
-- COLLATE BINARY documents SQLite's intended case-sensitive comparison.
WITH raw_codes AS (
 SELECT 'PURCHASE_ORDER' AS entity_type,po_id AS entity_id,
        'PO' AS status_entity,status_code,ship_to_base_id AS base_id,
        supplier_id FROM purchase_orders
 UNION ALL SELECT 'SHIPMENT',shipment_id,'SHIPMENT',status_code,
                  dest_base_id,supplier_id FROM shipments
 UNION ALL SELECT 'RECEIPT',receipt_id,'RECEIPT',status_code,
                  base_id,NULL FROM receipts
 UNION ALL SELECT 'LOAD',load_id,'LOAD',status_code,
                  base_id,NULL FROM loading_records
 UNION ALL SELECT 'INVOICE',invoice_id,'INVOICE',status_code,
                  NULL,supplier_id FROM invoices
 UNION ALL SELECT 'AIRCRAFT',aircraft_id,'AIRCRAFT',status_code,
                  NULL,NULL FROM aircraft
)
SELECT x.entity_type,x.entity_id,x.base_id,x.supplier_id,
       x.status_entity,x.status_code
FROM raw_codes x
WHERE NOT EXISTS (
 SELECT 1 FROM status_codes sc
 WHERE sc.entity_name=x.status_entity
   AND sc.status_code COLLATE BINARY=x.status_code COLLATE BINARY
)
ORDER BY x.entity_type,x.entity_id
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
       NULL,'status entity='||c.status_entity||'; raw code=['||c.status_code||']','OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='INVALID_STATUS'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type=c.entity_type
      AND e.entity_id=c.entity_id
  );
