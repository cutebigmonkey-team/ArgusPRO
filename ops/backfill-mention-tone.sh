#!/usr/bin/env bash
# Backfills posts.mention_tone (migration 0040_posts_mention_tone_column.sql)
# for existing rows, in bounded batches walking the primary key so no single
# UPDATE scans/locks the whole table and progress never re-scans already
# -processed rows. Safe to interrupt and re-run: pass the last printed
# "last id" as $2 to resume from there. Never prints DATABASE_URL or other
# secrets.
set -euo pipefail

secret_dir=/opt/arguspro/secrets
env_file="$secret_dir/arguspro.env"
batch_size="${1:-5000}"
last_id="${2:-00000000-0000-0000-0000-000000000000}"

if [[ ! -f "$env_file" ]]; then
    printf 'Missing %s\n' "$env_file" >&2
    exit 1
fi
database_url=$(grep -E '^DATABASE_URL=' "$env_file" | head -n1 | cut -d= -f2-)
if [[ -z "$database_url" ]]; then
    printf 'DATABASE_URL is empty in %s\n' "$env_file" >&2
    exit 1
fi

run_psql() {
    docker run --rm -i \
        -v "$secret_dir/supabase-ca.crt:/secrets/supabase-ca.crt:ro" \
        -e PGCONNECT_TIMEOUT=10 \
        -e "PGSSLROOTCERT=/secrets/supabase-ca.crt" \
        -e "PGSSLMODE=verify-full" \
        -e "DATABASE_URL=$database_url" \
        postgres:17-alpine \
        sh -c 'exec psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -qtA "$@"' _ "$@"
}

total=0
while true; do
    # Top-level statement must be UPDATE, not SELECT: Supabase's connection
    # pooler appears to route statements by leading keyword, and a
    # `WITH ... UPDATE ... RETURNING ... SELECT ... FROM updated` wrapper
    # (leading keyword SELECT) got misrouted to a read-only replica
    # mid-backfill ("cannot execute SELECT in a read-only transaction").
    sql=$(printf '%s' "
UPDATE posts SET mention_tone = CASE
    WHEN lower(coalesce(batch.text,'')||' '||coalesce(batch.content,'')) !~ '(дснс|гсчс|рятуваль|надзвичайн|пожежник|спасател|emergency service)' THEN ''
    WHEN lower(coalesce(batch.text,'')||' '||coalesce(batch.content,'')) ~ '(скарг|ганьб|бездіял|критик|обур|запізн|не приїх|коруп|поруш|провал|недбал|жалоб|бездейств|поздно|не приех|critic|failed)' THEN 'criticism'
    WHEN lower(coalesce(batch.text,'')||' '||coalesce(batch.content,'')) ~ '(дяку|подяк|молодц|геро|пишаєм|вдячн|спасиб|hero|thank)' THEN 'praise'
    ELSE 'other' END
FROM (SELECT id, text, content FROM posts WHERE id > '${last_id}'::uuid ORDER BY id LIMIT ${batch_size}) AS batch
WHERE posts.id = batch.id
RETURNING posts.id::text;
")
    result=$(run_psql -c "$sql")
    count=0
    new_last_id=""
    if [[ -n "$result" ]]; then
        count=$(printf '%s\n' "$result" | grep -c .)
        new_last_id=$(printf '%s\n' "$result" | sort | tail -1)
    fi
    total=$((total + count))
    printf 'Batch: %s rows (total %s so far), last id %s\n' "$count" "$total" "$new_last_id"
    if [[ "$count" -eq 0 || -z "$new_last_id" ]]; then
        break
    fi
    last_id="$new_last_id"
    sleep 0.5
done
printf 'Done. Total rows backfilled: %s\n' "$total"