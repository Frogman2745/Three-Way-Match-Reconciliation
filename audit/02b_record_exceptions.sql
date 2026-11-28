-- Record duplicate-invoice review candidates.
-- dollar_exposure means net cash already paid on the candidate invoice.
-- Unpaid candidates have exposure 0; their full billed amount appears in detail.
-- Reruns skip an existing rule and existing exceptions.

INSERT INTO exception_rules (
    rule_code, rule_name, default_severity, description
)
SELECT
    'DUP_INVOICE',
    'Suspected duplicate invoice',
    2,
    'A non-void invoice repeats a supplier invoice number or the same delivery bill.'
WHERE NOT EXISTS (
    SELECT 1 FROM exception_rules WHERE rule_code = 'DUP_INVOICE'
);

WITH scoped_invoices AS (
    SELECT
        i.invoice_id,
        i.supplier_id,
        UPPER(TRIM(i.vendor_invoice_number)) AS normalized_number,
        i.header_total
    FROM invoices AS i
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
),
bill_summary AS (
    SELECT
        l.invoice_id,
        COUNT(*) AS line_count,
        SUM(l.line_amount) AS line_total,
        MIN(l.bol_number_ref) AS first_bol,
        MAX(l.bol_number_ref) AS last_bol
    FROM invoice_lines AS l
    GROUP BY l.invoice_id
),
line_signature AS (
    SELECT
        l.invoice_id,
        l.bol_number_ref,
        l.product_id,
        l.qty_billed,
        l.uom,
        l.unit_price,
        l.line_amount,
        COUNT(*) AS occurrences
    FROM invoice_lines AS l
    GROUP BY
        l.invoice_id,
        l.bol_number_ref,
        l.product_id,
        l.qty_billed,
        l.uom,
        l.unit_price,
        l.line_amount
),
candidate_pairs AS (
    SELECT
        earlier.invoice_id AS reference_invoice_id,
        later.invoice_id AS candidate_invoice_id,
        CASE WHEN earlier.normalized_number = later.normalized_number
             THEN 1 ELSE 0 END AS same_number,
        CASE WHEN earlier.header_total = later.header_total
               AND es.line_count = ls.line_count
               AND es.line_total = ls.line_total
               AND es.first_bol = ls.first_bol
               AND es.last_bol = ls.last_bol
               AND es.first_bol IS NOT NULL
               AND NOT EXISTS (
                   SELECT 1
                   FROM line_signature AS el
                   WHERE el.invoice_id = earlier.invoice_id
                     AND NOT EXISTS (
                         SELECT 1
                         FROM line_signature AS ll
                         WHERE ll.invoice_id = later.invoice_id
                           AND ll.bol_number_ref = el.bol_number_ref
                           AND ll.product_id = el.product_id
                           AND ll.qty_billed = el.qty_billed
                           AND ll.uom = el.uom
                           AND ll.unit_price = el.unit_price
                           AND ll.line_amount = el.line_amount
                           AND ll.occurrences = el.occurrences
                     )
               )
               AND NOT EXISTS (
                   SELECT 1
                   FROM line_signature AS ll
                   WHERE ll.invoice_id = later.invoice_id
                     AND NOT EXISTS (
                         SELECT 1
                         FROM line_signature AS el
                         WHERE el.invoice_id = earlier.invoice_id
                           AND el.bol_number_ref = ll.bol_number_ref
                           AND el.product_id = ll.product_id
                           AND el.qty_billed = ll.qty_billed
                           AND el.uom = ll.uom
                           AND el.unit_price = ll.unit_price
                           AND el.line_amount = ll.line_amount
                           AND el.occurrences = ll.occurrences
                     )
               )
             THEN 1 ELSE 0 END AS same_bill
    FROM scoped_invoices AS earlier
    JOIN scoped_invoices AS later
      ON later.supplier_id = earlier.supplier_id
     AND later.invoice_id > earlier.invoice_id
    JOIN bill_summary AS es ON es.invoice_id = earlier.invoice_id
    JOIN bill_summary AS ls ON ls.invoice_id = later.invoice_id
    WHERE earlier.normalized_number = later.normalized_number
       OR (earlier.header_total = later.header_total
           AND es.line_count = ls.line_count
           AND es.line_total = ls.line_total
           AND es.first_bol = ls.first_bol
           AND es.last_bol = ls.last_bol
           AND es.first_bol IS NOT NULL)
),
matched_pairs AS (
    SELECT *
    FROM candidate_pairs
    WHERE same_number = 1 OR same_bill = 1
),
candidates AS (
    SELECT
        candidate_invoice_id AS invoice_id,
        MIN(reference_invoice_id) AS reference_invoice_id,
        CASE
            WHEN MAX(same_number) = 1 AND MAX(same_bill) = 1
                THEN 'NUMBER_AND_BILL'
            WHEN MAX(same_bill) = 1
                THEN 'SAME_BILL_DIFFERENT_NUMBER'
            ELSE 'SAME_NORMALIZED_NUMBER'
        END AS match_reason
    FROM matched_pairs
    GROUP BY candidate_invoice_id
),
payments_by_invoice AS (
    SELECT invoice_id, SUM(amount_paid) AS net_paid
    FROM payments
    GROUP BY invoice_id
)
INSERT INTO exceptions (
    rule_code,
    entity_type,
    entity_id,
    supplier_id,
    detected_at,
    severity,
    dollar_exposure,
    detail,
    status_code
)
SELECT
    er.rule_code,
    'INVOICE',
    c.invoice_id,
    i.supplier_id,
    CURRENT_TIMESTAMP,
    CASE WHEN COALESCE(p.net_paid, 0) > 0
         THEN er.default_severity ELSE er.default_severity + 1 END,
    COALESCE(p.net_paid, 0),
    'Match=' || c.match_reason
        || '; reference invoice=' || CAST(c.reference_invoice_id AS VARCHAR(20))
        || '; billed=' || CAST(i.header_total AS VARCHAR(30))
        || '; cash paid=' || CAST(COALESCE(p.net_paid, 0) AS VARCHAR(30)),
    'OPEN'
FROM candidates AS c
JOIN invoices AS i ON i.invoice_id = c.invoice_id
JOIN exception_rules AS er ON er.rule_code = 'DUP_INVOICE'
LEFT JOIN payments_by_invoice AS p ON p.invoice_id = c.invoice_id
WHERE NOT EXISTS (
    SELECT 1
    FROM exceptions AS e
    WHERE e.rule_code = er.rule_code
      AND e.entity_type = 'INVOICE'
      AND e.entity_id = c.invoice_id
);
