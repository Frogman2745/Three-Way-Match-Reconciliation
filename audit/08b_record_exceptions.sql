-- Generated from 08_manifests.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'MANIFEST_INCOMPLETE','Missing or incomplete manifest',3,'Noncancelled shipment lacks a manifest or required vendor document fields.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='MANIFEST_INCOMPLETE');

WITH candidates AS (
-- Shipments with absent or incomplete vendor manifests.
SELECT 'SHIPMENT' AS entity_type,s.shipment_id AS entity_id,
       s.dest_base_id AS base_id,s.supplier_id,
       CASE WHEN m.manifest_id IS NULL THEN 'MISSING_MANIFEST'
            WHEN m.po_number_ref LIKE 'PO-____-___'
              THEN 'TRUNCATED_PO_REFERENCE'
            ELSE 'INCOMPLETE_MANIFEST' END AS review_class,
       s.bol_number,m.manifest_id,
       m.po_number_ref,m.product_code_ref,m.declared_qty,
       m.declared_uom,m.seal_number,m.issued_date
FROM shipments s LEFT JOIN manifests m ON m.shipment_id=s.shipment_id
WHERE s.status_code<>'CANCELLED'
  AND (m.manifest_id IS NULL
    OR NULLIF(TRIM(m.po_number_ref),'') IS NULL
    OR m.po_number_ref LIKE 'PO-____-___'
    OR NULLIF(TRIM(m.product_code_ref),'') IS NULL
    OR m.declared_qty IS NULL
    OR NULLIF(TRIM(m.declared_uom),'') IS NULL
    OR NULLIF(TRIM(m.seal_number),'') IS NULL
    OR m.issued_date IS NULL)
ORDER BY s.shipment_id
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
       NULL,'class='||c.review_class||'; BOL='||c.bol_number||'; manifest id='||COALESCE(CAST(c.manifest_id AS VARCHAR(20)),'none'),'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='MANIFEST_INCOMPLETE'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type=c.entity_type
      AND e.entity_id=c.entity_id
  );
