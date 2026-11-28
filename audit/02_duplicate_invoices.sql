-- 02_duplicate_invoices.sql
-- Find: invoices billed twice.  Report the count after EACH step before moving on.
-- Scope: invoice_type = 'INVOICE' and not VOID.  Credit memos are NOT duplicates.

-- STEP A: exact duplicates.
--   Partition by supplier + the RAW vendor invoice number; flag rows after the first.
WITH ranked_invoices AS (
    SELECT
        i.invoice_id,
        i.supplier_id,
        i.vendor_invoice_number,
        i.ap_received_date,
        ROW_NUMBER() OVER (
            PARTITION BY i.supplier_id, i.vendor_invoice_number
            ORDER BY i.invoice_id
        ) AS invoice_sequence
    FROM invoices AS i
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
)
SELECT
    invoice_id,
    supplier_id,
    vendor_invoice_number,
    ap_received_date,
    invoice_sequence
FROM ranked_invoices
WHERE invoice_sequence > 1
ORDER BY supplier_id, vendor_invoice_number, invoice_sequence;


-- STEP B: normalized invoice number.
--   First look at the real values:
--     python tools/runsql.py -q "SELECT vendor_invoice_number FROM invoices ORDER BY 1 LIMIT 60"
--   Decide which cleanups you need (case, spaces, punctuation), then repeat step A on the cleaned value.
--   TRIM removes leading/trailing spaces; UPPER makes casing consistent.
--   Suffixes and punctuation stay intact because they may signal a real rebill.
WITH ranked_invoices AS (
    SELECT
        i.invoice_id,
        i.supplier_id,
        i.vendor_invoice_number,
        UPPER(TRIM(i.vendor_invoice_number)) AS normalized_number,
        i.invoice_type,
        i.status_code,
        ROW_NUMBER() OVER (
            PARTITION BY i.supplier_id, UPPER(TRIM(i.vendor_invoice_number))
            ORDER BY i.invoice_id
        ) AS invoice_sequence
    FROM invoices AS i
    WHERE i.invoice_type = 'INVOICE'
      AND i.status_code <> 'VOID'
)
SELECT
    invoice_id,
    supplier_id,
    vendor_invoice_number,
    normalized_number,
    status_code,
    invoice_sequence
FROM ranked_invoices
WHERE invoice_sequence > 1
ORDER BY supplier_id, normalized_number, invoice_sequence;


-- STEP C: same bill, different number.
--   Reduce each invoice to ONE row first (a fingerprint), then compare fingerprints.
--   Finally check: does any group contain a credit memo? If yes, your definition is too loose.
--   The summary narrows candidate pairs; the grouped line comparison verifies
--   the complete line multiset, including repeated identical lines.
WITH scoped_invoices AS (
    SELECT
        i.invoice_id,
        i.supplier_id,
        i.vendor_invoice_number,
        UPPER(TRIM(i.vendor_invoice_number)) AS normalized_number,
        i.header_total,
        i.status_code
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
        later.supplier_id,
        later.vendor_invoice_number,
        later.normalized_number,
        later.header_total,
        later.status_code,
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
)
SELECT
    candidate_invoice_id AS invoice_id,
    MIN(reference_invoice_id) AS reference_invoice_id,
    supplier_id,
    vendor_invoice_number,
    normalized_number,
    header_total,
    status_code,
    CASE
        WHEN MAX(same_number) = 1 AND MAX(same_bill) = 1 THEN 'NUMBER_AND_BILL'
        WHEN MAX(same_bill) = 1 THEN 'SAME_BILL_DIFFERENT_NUMBER'
        ELSE 'SAME_NORMALIZED_NUMBER'
    END AS match_reason
FROM matched_pairs
GROUP BY
    candidate_invoice_id,
    supplier_id,
    vendor_invoice_number,
    normalized_number,
    header_total,
    status_code
ORDER BY supplier_id, invoice_id;
