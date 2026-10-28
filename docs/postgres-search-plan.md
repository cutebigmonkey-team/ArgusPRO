# PostgreSQL search plan

Status: **migration `0035` prepared and reviewed locally; not applied**. OpenSearch/Elasticsearch remains off.

## Design

- Weighted multilingual FTS uses `to_tsvector('simple', ...)` over source name, text, content and category with an expression GIN index.
- `pg_trgm` covers short source-name and legacy-ID substring matching.
- Keyset indexes use `(published_at DESC, id DESC)` and variants prefixed by platform, region and source.
- API pagination should accept a `(published_at, id)` cursor, apply indexed filters server-side, cap page size, and avoid large offsets.
- Search and display remain separate: the query returns bounded post IDs/rank, then the API loads only those rows.

The original proposal used a generated STORED `tsvector`. On the live ~2.1 GiB `posts` table that would require a table rewrite. Migration `0035` now uses a GIN expression index and all large indexes use `CREATE INDEX CONCURRENTLY`. It must run with psql autocommit, never inside a transaction block.

## Live inventory

The live database already has:

- `idx_posts_origin_sortts`;
- `idx_posts_origin_platform`;
- `idx_posts_published_at (origin, published_at)`;
- `idx_posts_source_published`;
- `idx_posts_text_trgm` and `idx_posts_source_name_trgm`;
- the first composite index from legacy migration `0030`.

It does not have the proposed FTS expression index or the complete legacy `0030` trigram set. Migration `0035` avoids reusing existing index names and does not remove anything.

## Bounded plan evidence

`EXPLAIN (ANALYZE, BUFFERS)` was run read-only through Supabase TLS with a 60-second statement timeout and without selecting content:

- FTS control query: `origin='general'`, last one day, term `пожежа`, limit 25. PostgreSQL used a backward scan on `idx_posts_published_at`; execution was 2.893 ms, 17 shared buffers, zero matching rows in that narrow window.
- Current API control: `origin='general' ORDER BY sort_ts DESC LIMIT 25`. PostgreSQL used `idx_posts_origin_sortts`; execution was 2.286 ms, 35 shared buffers.

The narrow FTS result proves the bounded filter path is safe; it does not justify building a full-table GIN index by itself. Before approval, run representative Ukrainian/Russian/English terms over approved date windows, record p50/p95 and estimate index size/build time. Apply `0035` only if those measurements show a real search need and the Supabase maintenance window can absorb the concurrent 2+ GiB scan.

## OpenSearch gate

Do not deploy OpenSearch unless indexed PostgreSQL FTS fails measured latency/relevance requirements at materially larger scale or complex aggregations demand it, and only on a separately sized VM. Current evidence does not meet that gate.
