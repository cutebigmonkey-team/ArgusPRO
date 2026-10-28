\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;

SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename = 'posts'
  AND (
      indexdef ILIKE '%published_at%' OR
      indexdef ILIKE '%sort_ts%' OR
      indexdef ILIKE '%gin%' OR
      indexdef ILIKE '%source_id%'
  )
ORDER BY indexname;

EXPLAIN (ANALYZE, BUFFERS, TIMING, SUMMARY)
SELECT id
FROM posts
WHERE origin = 'general'
  AND published_at >= now() - interval '1 day'
  AND (
      setweight(to_tsvector('simple', coalesce(source_name, '')), 'A') ||
      setweight(to_tsvector('simple', coalesce(text, '')), 'A') ||
      setweight(to_tsvector('simple', coalesce(content, '')), 'B') ||
      setweight(to_tsvector('simple', coalesce(category, '')), 'C')
  ) @@ plainto_tsquery('simple', 'пожежа')
ORDER BY published_at DESC, id DESC
LIMIT 25;

EXPLAIN (ANALYZE, BUFFERS, TIMING, SUMMARY)
SELECT id
FROM posts
WHERE origin = 'general'
ORDER BY sort_ts DESC
LIMIT 25;

ROLLBACK;
