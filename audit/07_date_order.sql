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
ORDER BY entity_type,entity_id,review_class;
