-- Generated from 12_monthly_roll_forward.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'ROLL_FORWARD_GAP','Physical count differs from expected stock',2,'Closing count variance exceeds one percent of accepted throughput.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='ROLL_FORWARD_GAP');

WITH candidates AS (
-- Reconcile each closing physical count to the prior count for that
-- base/product. Each source is aggregated separately before joining, so
-- receipts x loads x adjustments cannot multiply quantities.
-- Variance = physical closing count - expected closing count.
-- Throughput = received concentrate gallons + loaded concentrate gallons.
-- Approved review threshold = 1% of throughput, with no minimum floor.

WITH ordered_counts AS (
    SELECT
        c.count_id AS closing_count_id,
        c.base_id,
        c.product_id,
        c.counted_at AS closing_at,
        c.qty_conc_gal AS actual_closing_gal,
        LAG(c.counted_at) OVER (
            PARTITION BY c.base_id, c.product_id
            ORDER BY c.counted_at, c.count_id
        ) AS opening_at,
        LAG(c.qty_conc_gal) OVER (
            PARTITION BY c.base_id, c.product_id
            ORDER BY c.counted_at, c.count_id
        ) AS opening_gal
    FROM inventory_counts AS c
),
periods AS (
    SELECT * FROM ordered_counts WHERE opening_at IS NOT NULL
),
receipt_totals AS (
    SELECT
        q.closing_count_id,
        SUM(CASE WHEN r.status_code = 'POSTED' THEN 1 ELSE 0 END)
            AS posted_receipts,
        COALESCE(SUM(CASE
            WHEN r.status_code = 'POSTED' AND r.uom = 'GAL'
                THEN r.qty_received
            WHEN r.status_code = 'POSTED' AND r.uom = 'LB'
                THEN r.qty_received / p.lb_per_gal
            ELSE 0 END), 0) AS received_conc_gal
        ,SUM(CASE WHEN r.status_code NOT IN ('POSTED', 'REVERSED')
                  THEN 1 ELSE 0 END) AS uncertain_receipts
        ,COALESCE(SUM(CASE
            WHEN r.status_code NOT IN ('POSTED', 'REVERSED')
             AND r.uom = 'GAL' THEN r.qty_received
            WHEN r.status_code NOT IN ('POSTED', 'REVERSED')
             AND r.uom = 'LB' THEN r.qty_received / p.lb_per_gal
            ELSE 0 END), 0) AS uncertain_received_conc_gal
    FROM periods AS q
    JOIN products AS p ON p.product_id = q.product_id
    LEFT JOIN receipts AS r
      ON r.base_id = q.base_id
     AND r.product_id = q.product_id
     AND r.received_at > q.opening_at
     AND r.received_at <= q.closing_at
    GROUP BY q.closing_count_id
),
load_totals AS (
    SELECT
        q.closing_count_id,
        SUM(CASE WHEN l.status_code = 'COMPLETED' THEN 1 ELSE 0 END)
            AS completed_loads,
        COALESCE(SUM(CASE WHEN l.status_code = 'COMPLETED'
            THEN l.mixed_gal_loaded / (1 + p.water_gal_per_conc_gal)
            ELSE 0 END), 0) AS loaded_conc_gal,
        SUM(CASE WHEN l.status_code NOT IN ('COMPLETED', 'CANCELLED')
                 THEN 1 ELSE 0 END) AS uncertain_loads,
        COALESCE(SUM(CASE
            WHEN l.status_code NOT IN ('COMPLETED', 'CANCELLED')
            THEN l.mixed_gal_loaded / (1 + p.water_gal_per_conc_gal)
            ELSE 0 END), 0) AS uncertain_loaded_conc_gal
    FROM periods AS q
    JOIN products AS p ON p.product_id = q.product_id
    LEFT JOIN loading_records AS l
      ON l.base_id = q.base_id
     AND l.product_id = q.product_id
     AND l.loaded_at > q.opening_at
     AND l.loaded_at <= q.closing_at
    GROUP BY q.closing_count_id
),
adjustment_totals AS (
    SELECT
        q.closing_count_id,
        COUNT(a.adjustment_id) AS adjustments,
        COALESCE(SUM(a.qty_conc_gal), 0) AS adjustment_conc_gal
    FROM periods AS q
    LEFT JOIN inventory_adjustments AS a
      ON a.base_id = q.base_id
     AND a.product_id = q.product_id
     AND a.adjusted_at > q.opening_at
     AND a.adjusted_at <= q.closing_at
    GROUP BY q.closing_count_id
),
reconciled AS (
    SELECT
        q.closing_count_id,
        q.base_id,
        q.product_id,
        q.opening_at,
        q.closing_at,
        q.opening_gal,
        rt.posted_receipts,
        rt.received_conc_gal,
        rt.uncertain_receipts,
        rt.uncertain_received_conc_gal,
        lt.completed_loads,
        lt.loaded_conc_gal,
        lt.uncertain_loads,
        lt.uncertain_loaded_conc_gal,
        at.adjustments,
        at.adjustment_conc_gal,
        q.opening_gal + rt.received_conc_gal
            - lt.loaded_conc_gal + at.adjustment_conc_gal
            AS expected_closing_gal,
        q.opening_gal + rt.received_conc_gal
            + rt.uncertain_received_conc_gal
            - lt.loaded_conc_gal - lt.uncertain_loaded_conc_gal
            + at.adjustment_conc_gal
            AS possible_closing_if_uncertain_active_gal,
        q.actual_closing_gal,
        0.01 * (rt.received_conc_gal + lt.loaded_conc_gal)
            AS tolerance_gal
    FROM periods AS q
    JOIN receipt_totals AS rt ON rt.closing_count_id = q.closing_count_id
    JOIN load_totals AS lt ON lt.closing_count_id = q.closing_count_id
    JOIN adjustment_totals AS at ON at.closing_count_id = q.closing_count_id
)
SELECT
    r.closing_count_id,
    b.base_code,
    p.product_code,
    r.opening_at,
    r.closing_at,
    ROUND(r.opening_gal, 2) AS opening_gal,
    r.posted_receipts,
    ROUND(r.received_conc_gal, 2) AS received_conc_gal,
    r.uncertain_receipts,
    ROUND(r.uncertain_received_conc_gal, 2) AS uncertain_received_conc_gal,
    r.completed_loads,
    ROUND(r.loaded_conc_gal, 2) AS loaded_conc_gal,
    r.uncertain_loads,
    ROUND(r.uncertain_loaded_conc_gal, 2) AS uncertain_loaded_conc_gal,
    r.adjustments,
    ROUND(r.adjustment_conc_gal, 2) AS adjustment_conc_gal,
    ROUND(r.expected_closing_gal, 2) AS expected_closing_gal,
    ROUND(r.actual_closing_gal, 2) AS actual_closing_gal,
    ROUND(r.actual_closing_gal - r.expected_closing_gal, 2)
        AS actual_minus_expected_gal,
    ROUND(r.actual_closing_gal - r.possible_closing_if_uncertain_active_gal, 2)
        AS variance_if_uncertain_active_gal,
    ROUND(r.tolerance_gal, 2) AS tolerance_gal
    ,CASE
        WHEN r.uncertain_receipts + r.uncertain_loads > 0
         AND ABS(r.actual_closing_gal - r.expected_closing_gal) > r.tolerance_gal
            THEN 'VARIANCE_AND_STATUS_REVIEW'
        WHEN r.uncertain_receipts + r.uncertain_loads > 0
            THEN 'STATUS_REVIEW'
        ELSE 'VARIANCE'
    END AS review_class
FROM reconciled AS r
JOIN bases AS b ON b.base_id = r.base_id
JOIN products AS p ON p.product_id = r.product_id
WHERE ABS(r.actual_closing_gal - r.expected_closing_gal) > r.tolerance_gal
   OR r.uncertain_receipts + r.uncertain_loads > 0
ORDER BY ABS(r.actual_closing_gal - r.expected_closing_gal) DESC,
         r.closing_count_id
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY 'INVENTORY_COUNT',c.closing_count_id
             ORDER BY c.closing_count_id
           ) AS recording_rank
    FROM candidates c
    WHERE c.review_class IN ('VARIANCE','VARIANCE_AND_STATUS_REVIEW')
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,'INVENTORY_COUNT',c.closing_count_id,(SELECT b.base_id FROM bases b WHERE b.base_code=c.base_code),
       NULL,CURRENT_TIMESTAMP,er.default_severity,
       NULL,'class='||c.review_class||'; actual-minus-expected gal='||c.actual_minus_expected_gal||'; tolerance gal='||c.tolerance_gal||'; alternate variance='||c.variance_if_uncertain_active_gal,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='ROLL_FORWARD_GAP'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='INVENTORY_COUNT'
      AND e.entity_id=c.closing_count_id
  );
