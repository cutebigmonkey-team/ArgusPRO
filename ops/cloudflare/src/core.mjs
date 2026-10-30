export const MAX_BYTES = 128 * 1024;
export const MAX_SOURCES = 20;

export function hourKey(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error('invalid_hour');
  return date.toISOString().slice(0, 13) + ':00:00.000Z';
}

export function runId(sourceId, hour) {
  if (!/^sheet-[a-f0-9]{24}$/.test(sourceId)) throw new Error('invalid_source_id');
  return `${hourKey(hour).slice(0, 13).replaceAll('-', '').replace('T', '-')}-${sourceId}`;
}

export function validateSources(sources) {
  if (sources.length !== MAX_SOURCES) throw new Error('exactly_20_sources_required');
  const ids = new Set(), urls = new Set();
  for (const source of sources) {
    runId(source.id, Date.now());
    const url = new URL(source.feed_url);
    if (url.origin !== 'https://www.youtube.com' || url.pathname !== '/feeds/videos.xml' ||
        !/^UC[A-Za-z0-9_-]{22}$/.test(url.searchParams.get('channel_id') ?? '') ||
        [...url.searchParams.keys()].length !== 1 || url.hash || url.username || url.password)
      throw new Error('unsupported_feed');
    if (ids.has(source.id) || urls.has(source.feed_url)) throw new Error('duplicate_source');
    ids.add(source.id); urls.add(source.feed_url);
  }
  return sources;
}

export async function boundedText(response, max = MAX_BYTES) {
  if (Number(response.headers.get('content-length')) > max) {
    await response.body?.cancel(); throw new Error('response_too_large');
  }
  if (!response.body) return '';
  const reader = response.body.getReader(), decoder = new TextDecoder('utf-8', { fatal: true });
  let total = 0, body = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > max) throw new Error('response_too_large');
      body += decoder.decode(value, { stream: true });
    }
    return body + decoder.decode();
  } finally { await reader.cancel().catch(() => {}); }
}

export async function fetchFeed(source, state = {}, fetcher = fetch) {
  const started = Date.now();
  const headers = { 'User-Agent': 'ArgusPRO/1.0 public-feed-reader', 'Accept': 'application/atom+xml,application/rss+xml' };
  if (state?.etag) headers['If-None-Match'] = state.etag;
  if (state?.last_modified) headers['If-Modified-Since'] = state.last_modified;
  let result;
  try {
    // No cookies, credentials, proxy rotation, redirects, or challenge handling.
    const response = await fetcher(source.feed_url, { headers, redirect: 'manual', signal: AbortSignal.timeout(15000) });
    const http_status = response.status;
    if (http_status === 304) result = { status: 'not_modified', http_status, body: null, bytes: 0 };
    else if (http_status !== 200) {
      await response.body?.cancel();
      result = { status: [401, 403, 429].includes(http_status) ? 'restricted' : 'http_error', http_status, body: null, bytes: 0 };
    } else {
      const body = await boundedText(response);
      if (!/<(?:feed|rss)(?:\s|>)/i.test(body.slice(0, 4096))) result = { status: 'not_a_feed', http_status, body: null, bytes: 0 };
      else result = { status: 'fetched', http_status, body, bytes: new TextEncoder().encode(body).byteLength,
        etag: response.headers.get('etag')?.slice(0, 512) ?? null,
        last_modified: response.headers.get('last-modified')?.slice(0, 128) ?? null };
    }
  } catch (error) {
    result = { status: error.message === 'response_too_large' ? 'oversized' : 'fetch_error', http_status: null, body: null, bytes: 0 };
  }
  return { ...result, wall_ms: Date.now() - started, observed_at: new Date().toISOString() };
}

export async function authorized(request, token) {
  if (!token || token.length < 32) return false;
  const received = request.headers.get('authorization') ?? '';
  if (received.length > 256) return false;
  const digest = async text => new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)));
  const a = await digest(received), b = await digest(`Bearer ${token}`);
  let difference = 0;
  for (let i = 0; i < a.length; i++) difference |= a[i] ^ b[i];
  return difference === 0;
}
