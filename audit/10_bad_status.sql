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
ORDER BY x.entity_type,x.entity_id;
