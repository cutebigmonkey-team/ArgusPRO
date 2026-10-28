\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SELECT legacy_id, count(*) AS sources_sharing_this_legacy_id,
       string_agg(DISTINCT p.key, ',') AS platforms
FROM sources s JOIN platforms p ON p.id = s.platform_id
WHERE legacy_id IS NOT NULL
GROUP BY legacy_id
HAVING count(*) > 1
ORDER BY count(*) DESC
LIMIT 15;

SELECT count(*) AS total_legacy_ids, count(*) FILTER (WHERE cnt > 1) AS duplicated_legacy_ids
FROM (SELECT legacy_id, count(*) AS cnt FROM sources WHERE legacy_id IS NOT NULL GROUP BY legacy_id) x;
ROLLBACK;
