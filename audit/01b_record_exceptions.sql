-- 01b_record_exceptions.sql
-- Record the findings of 01_received_without_po.sql in exception_rules / exceptions.
-- Safe to re-run: the NOT EXISTS guards skip anything already recorded.

INSERT INTO exception_rules (
    rule_code,
    rule_name,
    default_severity,
    description
)
SELECT
    'REC_NO_PO',
    'Receipt without linked PO',
    2,
    'A posted receipt has no linked purchase order line.'
WHERE NOT EXISTS (
    SELECT 1
    FROM exception_rules
    WHERE rule_code = 'REC_NO_PO'
);

INSERT INTO exceptions (
    rule_code,
    entity_type,
    entity_id,
    base_id,
    supplier_id,
    detected_at,
    severity,
    dollar_exposure,
    detail,
    status_code
)
SELECT
    'REC_NO_PO',
    'RECEIPT',
    r.receipt_id,
    r.base_id,
    sh.supplier_id,
    CURRENT_TIMESTAMP,
    2,
    NULL,
    'Posted receipt has no linked PO line.',
    'OPEN'
FROM receipts AS r
LEFT JOIN shipments AS sh
    ON r.shipment_id = sh.shipment_id
WHERE r.status_code = 'POSTED'
  AND r.po_line_id IS NULL
  AND NOT EXISTS (
      SELECT 1
      FROM exceptions AS e
      WHERE e.rule_code = 'REC_NO_PO'
        AND e.entity_type = 'RECEIPT'
        AND e.entity_id = r.receipt_id
  );
