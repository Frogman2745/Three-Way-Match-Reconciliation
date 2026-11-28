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
ORDER BY s.shipment_id;
