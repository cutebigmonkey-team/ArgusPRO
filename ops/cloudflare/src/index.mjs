import { WorkflowEntrypoint } from 'cloudflare:workers';
import { SOURCES } from './sources.mjs';
import { authorized, boundedText, fetchFeed, hourKey, runId, validateSources } from './core.mjs';

const sources = validateSources(SOURCES);
const json = (data, status = 200) => Response.json(data, { status, headers: { 'Cache-Control': 'no-store' } });
const retry = { retries: { limit: 2, delay: '10 seconds', backoff: 'exponential' }, timeout: '30 seconds' };

export class FeedProbe extends WorkflowEntrypoint {
  async run(event, step) {
    const { source_id, hour } = event.payload;
    const source = sources.find(item => item.id === source_id);
    if (!source) throw new Error('unknown_source');
    const id = runId(source_id, hour);
    const state = await step.do('read-source-state', retry, async () =>
      await this.env.DB.prepare('SELECT etag, last_modified FROM source_state WHERE source_id = ?').bind(source_id).first());
    // Fetch failures become measured outcomes. No automatic retries on the source.
    const result = await step.do('fetch-public-feed', { retries: { limit: 0, delay: '1 second' }, timeout: '30 seconds' },
      () => fetchFeed(source, state));
    await step.do('persist-result', retry, async () => {
      const statements = [this.env.DB.prepare(`UPDATE probe_runs SET status=?, http_status=?, wall_ms=?, bytes=?, body=CASE WHEN acknowledged_at IS NULL THEN ? ELSE NULL END, observed_at=? WHERE id=?`)
        .bind(result.status, result.http_status, result.wall_ms, result.bytes, result.body, result.observed_at, id)];
      if (result.status === 'fetched') statements.push(this.env.DB.prepare(`INSERT INTO source_state(source_id, observed_at, etag, last_modified) VALUES(?,?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET observed_at=excluded.observed_at, etag=excluded.etag, last_modified=excluded.last_modified
        WHERE excluded.observed_at > source_state.observed_at`).bind(source_id, result.observed_at, result.etag, result.last_modified));
      await this.env.DB.batch(statements);
      console.log(JSON.stringify({ event: 'probe_result', id, source_id, status: result.status, bytes: result.bytes, wall_ms: result.wall_ms, application_steps: 3 }));
      return { id, status: result.status };
    });
    return { id, status: result.status };
  }
}

export async function schedule(env, time) {
  if (env.COLLECTION_ENABLED !== 'true') return { enabled: false };
  const hour = hourKey(time);
  // Unique source/hour IDs bound manual and cron launches to 480 instances/day.
  await env.DB.batch(sources.map(source => env.DB.prepare('INSERT OR IGNORE INTO probe_runs(id,source_id,hour) VALUES(?,?,?)')
    .bind(runId(source.id, hour), source.id, hour)));
  const instances = sources.map(source => ({ id: runId(source.id, hour), params: { source_id: source.id, hour } }));
  const result = await env.FEED_PROBE.createBatch({ instances });
  const errors = result.errors.filter(error => error.code !== 10405);
  if (errors.length) console.error(JSON.stringify({ event: 'dispatch_errors', count: errors.length, codes: errors.map(e => e.code) }));
  // Keep pending bodies 72h, and small measurement rows for 30 days. Expiration is explicit.
  await env.DB.batch([
    env.DB.prepare("UPDATE probe_runs SET body=NULL, status='expired' WHERE body IS NOT NULL AND acknowledged_at IS NULL AND hour < ?").bind(new Date(Date.parse(hour) - 72 * 3600000).toISOString()),
    env.DB.prepare('DELETE FROM probe_runs WHERE hour < ?').bind(new Date(Date.parse(hour) - 30 * 86400000).toISOString())
  ]);
  if (errors.length) throw new Error('workflow_dispatch_failed');
  return { enabled: true, scheduled: result.created.length, already_exists: result.errors.length, hour };
}

async function reconcileFailures(env) {
  const before = new Date(Date.now() - 15 * 60000).toISOString();
  const pending = await env.DB.prepare("SELECT id FROM probe_runs WHERE status='scheduled' AND hour < ? ORDER BY id LIMIT 20").bind(before).all();
  for (const row of pending.results) {
    let status;
    try { status = (await (await env.FEED_PROBE.get(row.id)).status()).status; }
    catch { continue; } // Keep unknown dispatches visible; never label them successful.
    if (['errored', 'terminated', 'complete'].includes(status)) {
      await env.DB.prepare("UPDATE probe_runs SET status=?, observed_at=? WHERE id=? AND status='scheduled'")
        .bind(status === 'complete' ? 'missing_result' : 'workflow_error', new Date().toISOString(), row.id).run();
    }
  }
}

export default {
  async scheduled(controller, env, ctx) { ctx.waitUntil(schedule(env, controller.scheduledTime)); },
  async fetch(request, env) {
    if (!await authorized(request, env.PROTOTYPE_TOKEN)) return json({ error: 'unauthorized' }, 401);
    const url = new URL(request.url);
    if (request.method === 'GET' && url.pathname === '/health') return json({ enabled: env.COLLECTION_ENABLED === 'true', source_count: sources.length, workflow: 'argus-feed-probe' });
    if (request.method === 'GET' && url.pathname === '/status') {
      const id = url.searchParams.get('id') ?? '';
      if (!/^\d{8}-\d{2}-sheet-[a-f0-9]{24}$/.test(id)) return json({ error: 'invalid_id' }, 400);
      const instance = await env.FEED_PROBE.get(id);
      const state = await instance.status();
      return json({ id, status: state.status });
    }
    if (request.method === 'POST' && url.pathname === '/run') return json(await schedule(env, Date.now()));
    if (request.method === 'GET' && url.pathname === '/results') {
      await reconcileFailures(env);
      // 20 * 128 KiB upper bound. Includes errors; errors must never disappear from measurements.
      const after = url.searchParams.get('after') ?? '';
      if (after && !/^\d{8}-\d{2}-sheet-[a-f0-9]{24}$/.test(after)) return json({ error: 'invalid_cursor' }, 400);
      const rows = await env.DB.prepare("SELECT * FROM probe_runs WHERE acknowledged_at IS NULL AND status <> 'scheduled' AND id > ? ORDER BY id LIMIT 20").bind(after).all();
      return json({ schema: 'argus-cloudflare-probe-v1', sources, results: rows.results });
    }
    if (request.method === 'POST' && url.pathname === '/ack') {
      if (Number(request.headers.get('content-length')) > 8192) return json({ error: 'too_large' }, 413);
      let payload;
      try { payload = JSON.parse(await boundedText(request, 8192)); }
      catch { return json({ error: 'invalid_json' }, 400); }
      if (!Array.isArray(payload.ids) || payload.ids.length > 20 || payload.ids.some(id => typeof id !== 'string' || !/^\d{8}-\d{2}-sheet-[a-f0-9]{24}$/.test(id))) return json({ error: 'invalid_ids' }, 400);
      await env.DB.batch(payload.ids.map(id => env.DB.prepare("UPDATE probe_runs SET acknowledged_at=COALESCE(acknowledged_at,?), body=NULL WHERE id=? AND status <> 'scheduled'")
        .bind(new Date().toISOString(), id)));
      return json({ acknowledged: payload.ids.length });
    }
    if (request.method === 'GET' && url.pathname === '/metrics') {
      const since = new Date(Date.now() - 86400000).toISOString();
      const rows = await env.DB.prepare('SELECT status, COUNT(*) AS runs, SUM(bytes) AS bytes, AVG(wall_ms) AS avg_fetch_wall_ms FROM probe_runs WHERE hour >= ? GROUP BY status').bind(since).all();
      return json({ window: 'last_24_hours', rows: rows.results, planned_daily_instances: 480, planned_daily_steps: 1440,
        cpu_ms: null, cpu_note: 'Use Cloudflare Workers metrics/trace CPU; fetch wall time is not CPU time.', actual_billed_steps: null,
        steps_note: 'Use Cloudflare Workflows analytics for actual step counts, including failed instances.', source_count: sources.length });
    }
    return json({ error: 'not_found' }, 404);
  }
};
