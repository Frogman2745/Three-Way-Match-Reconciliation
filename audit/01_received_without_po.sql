-- 01_received_without_po.sql
-- Find: deliveries the base accepted that no purchase order authorized.
-- Expected: 11 rows.

SELECT r.receipt_id,
       r.receipt_number,
       r.received_at,
       r.status_code,
       r.po_line_id,
       b.base_code,
       p.product_code,
       s.supplier_name,
       r.qty_received,
       r.uom
FROM receipts AS r
INNER JOIN bases AS b
    ON r.base_id = b.base_id
INNER JOIN products AS p
    ON r.product_id = p.product_id
LEFT JOIN shipments AS sh
    ON r.shipment_id = sh.shipment_id
LEFT JOIN suppliers AS s
    ON sh.supplier_id = s.supplier_id
WHERE r.status_code = 'POSTED'
  AND r.po_line_id IS NULL
ORDER BY r.received_at;
