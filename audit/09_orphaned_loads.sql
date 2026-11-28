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
ORDER BY l.load_id;
