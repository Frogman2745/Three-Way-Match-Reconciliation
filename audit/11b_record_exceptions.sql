-- Generated from 11_running_balance.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'NEGATIVE_STOCK','Pooled inventory becomes negative',2,'First completed load crossing below minus five concentrate gallons since a physical count.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='NEGATIVE_STOCK');

WITH candidates AS (
-- Pooled concentrate availability within each physical-count period.
-- A count anchors the next interval, preventing an old variance from
-- creating hundreds of later false alerts. Each event is in concentrate gal.
-- Report the first load crossing below -5 gal in each negative-balance
-- episode, plus every nonstandard-status movement for review. The second
-- balance shows the scenario if those uncertain movements were active.
-- Same-timestamp receipts precede loads by convention.

WITH count_periods AS (
    SELECT
        c.count_id,
        c.base_id,
        c.product_id,
        c.counted_at AS opening_at,
        c.qty_conc_gal AS opening_conc_gal,
        LEAD(c.counted_at) OVER (
            PARTITION BY c.base_id, c.product_id
            ORDER BY c.counted_at, c.count_id
        ) AS next_count_at
    FROM inventory_counts AS c
),
events AS (
    SELECT
        q.count_id AS opening_count_id,
        q.base_id, q.product_id, q.opening_at AS event_at,
        0 AS event_priority, q.count_id AS event_id,
        'COUNT' AS event_type, q.opening_conc_gal AS delta_conc_gal,
        q.opening_conc_gal AS possible_delta_conc_gal,
        'COUNT' AS raw_status_code
    FROM count_periods AS q

    UNION ALL

    SELECT
        q.count_id, r.base_id, r.product_id, r.received_at,
        1, r.receipt_id, 'RECEIPT',
        CASE WHEN r.status_code = 'POSTED'
             THEN CASE WHEN r.uom = 'GAL' THEN r.qty_received
                       WHEN r.uom = 'LB' THEN r.qty_received / p.lb_per_gal END
             ELSE 0 END,
        CASE WHEN r.uom = 'GAL' THEN r.qty_received
             WHEN r.uom = 'LB' THEN r.qty_received / p.lb_per_gal END,
        r.status_code
    FROM count_periods AS q
    JOIN receipts AS r
      ON r.base_id = q.base_id AND r.product_id = q.product_id
     AND r.received_at > q.opening_at
     AND (q.next_count_at IS NULL OR r.received_at <= q.next_count_at)
    JOIN products AS p ON p.product_id = r.product_id
    WHERE r.status_code <> 'REVERSED'
      AND r.uom IN ('GAL', 'LB')

    UNION ALL

    SELECT
        q.count_id, a.base_id, a.product_id, a.adjusted_at,
        2, a.adjustment_id, 'ADJUSTMENT', a.qty_conc_gal,
        a.qty_conc_gal, 'APPROVED'
    FROM count_periods AS q
    JOIN inventory_adjustments AS a
      ON a.base_id = q.base_id AND a.product_id = q.product_id
     AND a.adjusted_at > q.opening_at
     AND (q.next_count_at IS NULL OR a.adjusted_at <= q.next_count_at)

    UNION ALL

    SELECT
        q.count_id, l.base_id, l.product_id, l.loaded_at,
        3, l.load_id, 'LOAD',
        CASE WHEN l.status_code = 'COMPLETED'
             THEN -l.mixed_gal_loaded / (1 + p.water_gal_per_conc_gal)
             ELSE 0 END,
        -l.mixed_gal_loaded / (1 + p.water_gal_per_conc_gal),
        l.status_code
    FROM count_periods AS q
    JOIN loading_records AS l
      ON l.base_id = q.base_id AND l.product_id = q.product_id
     AND l.loaded_at > q.opening_at
     AND (q.next_count_at IS NULL OR l.loaded_at <= q.next_count_at)
    JOIN products AS p ON p.product_id = l.product_id
    WHERE l.status_code <> 'CANCELLED'
),
running AS (
    SELECT
        e.*,
        SUM(e.delta_conc_gal) OVER (
            PARTITION BY e.opening_count_id
            ORDER BY e.event_at, e.event_priority, e.event_id
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS expected_on_hand_conc_gal,
        SUM(e.possible_delta_conc_gal) OVER (
            PARTITION BY e.opening_count_id
            ORDER BY e.event_at, e.event_priority, e.event_id
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS possible_on_hand_conc_gal
    FROM events AS e
)
SELECT
    r.event_id,
    r.opening_count_id,
    b.base_code,
    p.product_code,
    r.event_at,
    r.event_type,
    r.raw_status_code,
    ROUND(r.possible_delta_conc_gal, 2) AS signed_event_conc_gal,
    ROUND(r.expected_on_hand_conc_gal - r.delta_conc_gal, 2)
        AS on_hand_before_load_gal,
    ROUND(r.expected_on_hand_conc_gal, 2) AS on_hand_after_load_gal,
    CASE WHEN r.event_type = 'LOAD' AND r.raw_status_code = 'COMPLETED'
         THEN ROUND(-r.expected_on_hand_conc_gal, 2) END
         AS shortfall_conc_gal,
    ROUND(r.possible_on_hand_conc_gal, 2)
        AS on_hand_if_uncertain_active_gal,
    CASE WHEN r.event_type = 'RECEIPT'
               AND r.raw_status_code <> 'POSTED'
           OR r.event_type = 'LOAD'
               AND r.raw_status_code <> 'COMPLETED'
         THEN 'STATUS_REVIEW'
         ELSE 'NEGATIVE_BALANCE' END AS review_class
FROM running AS r
JOIN bases AS b ON b.base_id = r.base_id
JOIN products AS p ON p.product_id = r.product_id
WHERE (r.event_type = 'LOAD'
       AND r.raw_status_code = 'COMPLETED'
       AND r.expected_on_hand_conc_gal < -5
       AND r.expected_on_hand_conc_gal - r.delta_conc_gal >= -5)
   OR (r.event_type = 'RECEIPT' AND r.raw_status_code <> 'POSTED')
   OR (r.event_type = 'LOAD' AND r.raw_status_code <> 'COMPLETED')
ORDER BY r.event_at, r.event_id
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY 'LOAD',c.event_id
             ORDER BY c.event_id
           ) AS recording_rank
    FROM candidates c
    WHERE c.review_class='NEGATIVE_BALANCE'
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,'LOAD',c.event_id,(SELECT b.base_id FROM bases b WHERE b.base_code=c.base_code),
       NULL,CURRENT_TIMESTAMP,er.default_severity,
       NULL,'opening count='||c.opening_count_id||'; shortfall gal='||c.shortfall_conc_gal||'; uncertain-active balance='||c.on_hand_if_uncertain_active_gal,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='NEGATIVE_STOCK'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='LOAD'
      AND e.entity_id=c.event_id
  );
