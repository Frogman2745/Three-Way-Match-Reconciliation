-- WORKED EXAMPLE (different question, same pattern). Not an audit finding.
-- Question: list every person with their role and home base code.
-- Some staff (HQ buyers, AP clerks) have NO home base (home_base_id IS NULL).

-- INNER JOIN: HQ staff silently disappear.
SELECT p.employee_code, p.role_code, b.base_code
FROM personnel AS p
INNER JOIN bases AS b ON b.base_id = p.home_base_id;

-- LEFT JOIN: every person is kept; base_code is NULL where there is no base.
SELECT p.employee_code, p.role_code, b.base_code
FROM personnel AS p
LEFT JOIN bases AS b ON b.base_id = p.home_base_id;
