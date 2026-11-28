-- Generated from 09_orphaned_loads.sql; do not hand-edit without syncing.
-- Review candidates only. Safe to rerun; existing adjudications remain intact.
INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)
SELECT 'ORPHAN_LOAD_TAIL','Load with unmatched aircraft identifier',3,'Active loading record has no matching aircraft after normalizing case and separators.'
WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='ORPHAN_LOAD_TAIL');

WITH candidates AS (
-- Imported text key: separator, whitespace and case variants are not orphans.
SELECT l.load_id AS entity_id,l.base_id,l.aircraft_tail,
       REPLACE(REPLACE(UPPER(TRIM(l.aircraft_tail)),'-',''),' ','')
           AS normalized_tail,
       l.load_ticket_number,l.loaded_at,l.status_code
FROM loading_records l
WHERE l.status_code<>'CANCELLED'
  AND NOT EXISTS (
      SELECT 1 FROM aircraft a
      WHERE REPLACE(REPLACE(UPPER(TRIM(a.tail_number)),'-',''),' ','')
          = REPLACE(REPLACE(UPPER(TRIM(l.aircraft_tail)),'-',''),' ','')
  )
ORDER BY l.load_id
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY 'LOAD',c.entity_id
             ORDER BY c.entity_id
           ) AS recording_rank
    FROM candidates c
    WHERE 1=1
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,'LOAD',c.entity_id,c.base_id,
       NULL,CURRENT_TIMESTAMP,er.default_severity,
       NULL,'ticket='||c.load_ticket_number||'; raw tail='||c.aircraft_tail||'; normalized='||c.normalized_tail,'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='ORPHAN_LOAD_TAIL'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type='LOAD'
      AND e.entity_id=c.entity_id
  );
