-- Generated from 07_date_order.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'DATE_ORDER_REVIEW','Date ordering inconsistency',3,'A recorded transaction precedes its prerequisite; source dates and late entry require investigation.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='DATE_ORDER_REVIEW');

WITH candidates AS (
-- Date-only comparisons where only a date is available; do not invent
-- intraday order. Pooled inventory consumption is tested in check 11.
SELECT 'RECEIPT' AS entity_type,r.receipt_id AS entity_id,r.base_id,
       s.supplier_id,'RECEIPT_BEFORE_SHIP' AS review_class,
       r.received_at AS event_at,s.ship_date AS reference_at
FROM receipts r JOIN shipments s ON s.shipment_id=r.shipment_id
WHERE r.status_code='POSTED'
  AND SUBSTR(r.received_at,1,10)<s.ship_date
UNION ALL
SELECT 'RECEIPT',r.receipt_id,r.base_id,s.supplier_id,
       'POSTED_BEFORE_PHYSICAL_RECEIPT',r.posted_at,r.received_at
FROM receipts r LEFT JOIN shipments s ON s.shipment_id=r.shipment_id
WHERE r.status_code='POSTED' AND r.posted_at<r.received_at
UNION ALL
SELECT 'PAYMENT',p.payment_id,NULL,i.supplier_id,
       'PAYMENT_BEFORE_INVOICE',p.payment_date,i.invoice_date
FROM payments p JOIN invoices i ON i.invoice_id=p.invoice_id
WHERE p.payment_date<i.invoice_date
ORDER BY entity_type,entity_id,review_class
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
       NULL,'class='||c.review_class||'; event='||c.event_at||'; prerequisite='||c.reference_at,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='DATE_ORDER_REVIEW'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type=c.entity_type
      AND e.entity_id=c.entity_id
  );
