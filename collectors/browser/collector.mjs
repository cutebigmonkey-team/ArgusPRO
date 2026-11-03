import fs from "node:fs";
import process from "node:process";
import { chromium } from "playwright";
import pg from "pg";

const { Client } = pg;
const supported = new Set([
  "facebook", "instagram", "x", "threads", "tiktok", "ok", "max", "dsns-browser",
]);
const platform = process.env.ARGUS_PLATFORM ?? "";
const mode = process.env.ARGUS_COLLECTOR_MODE ?? "shadow";
const stopping = { value: false };
process.on("SIGINT", () => { stopping.value = true; });
process.on("SIGTERM", () => { stopping.value = true; });

function log(event, fields = {}) {
  process.stdout.write(`${JSON.stringify({ component: "browser_collector", event, platform, ...fields })}\n`);
}

function loadSecretEnv() {
  try {
    for (const line of fs.readFileSync("/run/secrets/arguspro.env", "utf8").split(/\r?\n/)) {
      const at = line.indexOf("=");
      if (at < 1) continue;
      const key = line.slice(0, at);
      if (process.env[key] === undefined) process.env[key] = line.slice(at + 1);
    }
  } catch {}
}

function integer(name, fallback, minimum, maximum) {
  const parsed = Number.parseInt(process.env[name] ?? "", 10);
  return Math.max(minimum, Math.min(maximum, Number.isFinite(parsed) ? parsed : fallback));
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function connectDatabase() {
  const caPath = process.env.SUPABASE_CA_CERT_PATH ?? "";
  if (!process.env.DATABASE_URL || process.env.DB_SSLMODE !== "verify-full" || !caPath) {
    throw new Error("database_configuration_invalid");
  }
  const attempts = integer("ARGUS_DB_CONNECT_ATTEMPTS", 6, 1, 10);
  let backoff = 1000;
  for (let attempt = 1; attempt <= attempts && !stopping.value; attempt++) {
    const client = new Client({
      connectionString: process.env.DATABASE_URL,
      connectionTimeoutMillis: integer("DB_CONNECT_TIMEOUT", 10, 1, 60) * 1000,
      ssl: { ca: fs.readFileSync(caPath, "utf8"), rejectUnauthorized: true },
      application_name: `argus-${platform}-shadow`,
    });
    try {
      await client.connect();
      return client;
    } catch {
      await client.end().catch(() => {});
      log("db_connect_retry", { attempt });
      if (attempt < attempts) await delay(backoff);
      backoff = Math.min(backoff * 2, 30_000);
    }
  }
  throw new Error("database_unavailable");
}

const credentialFiles = {
  facebook: ["FACEBOOK_COOKIES_PATH", "/run/secrets/collector-cookies/facebook.json"],
  instagram: ["INSTAGRAM_COOKIES_PATH", "/run/secrets/collector-cookies/instagram.json"],
  x: ["X_COOKIES_PATH", "/run/secrets/collector-cookies/x.json"],
  threads: ["THREADS_COOKIES_PATH", "/run/secrets/collector-cookies/threads.json"],
  tiktok: ["TIKTOK_COOKIES_PATH", "/run/secrets/collector-cookies/tiktok.json"],
  ok: ["OK_COOKIES_PATH", "/run/secrets/collector-cookies/ok.json"],
  max: ["MAX_COOKIES_PATH", "/run/secrets/collector-cookies/max.json"],
};

function cookieCredential() {
  const configured = credentialFiles[platform];
  if (!configured) return { cookies: [], error: null };
  const [name, fallback] = configured;
  const path = process.env[name] || fallback;
  try {
    const cookies = JSON.parse(fs.readFileSync(path, "utf8"));
    if (!Array.isArray(cookies) || cookies.length === 0) throw new Error("empty");
    return { cookies, error: null };
  } catch {
    return { cookies: [], error: `credentials_missing:${name}` };
  }
}

function challenge(text, html) {
  return /captcha|cf-turnstile|challenge-platform|just a moment|verify you are human/i.test(`${text}\n${html}`);
}

const contracts = {
  facebook: {
    hosts: ["facebook.com", "www.facebook.com", "m.facebook.com", "mbasic.facebook.com"],
    identity: /(?:story_fbid=|\/(?:posts|permalink)\/)([A-Za-z0-9_-]+)/,
    prefix: "facebook",
  },
  instagram: {
    hosts: ["instagram.com", "www.instagram.com"], identity: /\/p\/([A-Za-z0-9_-]+)/,
    prefix: "instagram",
  },
  x: {
    hosts: ["x.com", "www.x.com", "twitter.com", "www.twitter.com"],
    identity: /\/status\/(\d+)/, prefix: "x",
  },
  threads: {
    hosts: ["threads.net", "www.threads.net", "threads.com", "www.threads.com"],
    identity: /\/post\/([A-Za-z0-9_-]+)/, prefix: "threads",
  },
  tiktok: {
    hosts: ["tiktok.com", "www.tiktok.com", "m.tiktok.com"],
    identity: /\/video\/(\d+)/, prefix: "tiktok",
  },
  ok: {
    hosts: ["ok.ru", "www.ok.ru", "m.ok.ru"],
    identity: /\/(?:topic|statuses)\/(\d+)/, prefix: "ok",
  },
  max: {
    hosts: ["max.ru", "www.max.ru"], identity: /\/post\/(\d+)/, prefix: "max",
  },
};

function hostnameAllowed(url, hosts) {
  try { return hosts.includes(new URL(url).hostname.toLowerCase()); } catch { return false; }
}

async function boundedGoto(page, url) {
  const timeout = integer("ARGUS_BROWSER_NAV_TIMEOUT_MS", 30_000, 5_000, 60_000);
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      await page.goto(url, { waitUntil: "domcontentloaded", timeout });
      return;
    } catch (error) {
      if (attempt === 2) throw error;
      await delay(1000 * attempt);
    }
  }
}

async function visibleXPosts(page, sourceUrl, limit) {
  const target = new URL(sourceUrl);
  const search = target.pathname === "/search" && target.searchParams.get("q");
  const profile = target.pathname.match(/^\/([A-Za-z0-9_]{1,15})(?:\/status\/(\d+))?\/?$/);
  if (!search && (!profile || ["search","home","explore","i","intent"].includes(profile[1].toLowerCase()))) {
    return {items: [], error: "unsupported_source_shape"};
  }
  const items = new Map();
  let idle = 0;
  for (let step = 0; step < 60 && idle < 3 && items.size < limit; step++) {
    const actual = new URL(page.url());
    if (!hostnameAllowed(actual.href, contracts.x.hosts) || actual.pathname !== target.pathname ||
        (search && actual.searchParams.get("q") !== search)) return {items: [], error: "unexpected_destination"};
    const cards = await page.locator("article[data-testid='tweet']").evaluateAll(nodes => nodes.map(card => {
      const time = card.querySelector("a[href*='/status/'] time");
      return {url: time?.closest("a")?.href, published_at: time?.dateTime,
        text: card.querySelector("[data-testid='tweetText']")?.innerText || "",
        images: Array.from(card.querySelectorAll("[data-testid='tweetPhoto'] img,video[poster]"), n => n.poster || n.src),
        videos: Array.from(card.querySelectorAll("video"), n => n.currentSrc).filter(url => url.startsWith("https://"))};
    }));
    const previous = items.size;
    for (const card of cards) {
      if (!hostnameAllowed(card.url, contracts.x.hosts)) continue;
      const link = new URL(card.url);
      const post = /^\/([A-Za-z0-9_]{1,15})\/status\/(\d+)\/?$/.exec(link.pathname);
      if (!post || (!search && (post[1].toLowerCase() !== profile[1].toLowerCase() ||
          (profile[2] && profile[2] !== post[2])))) continue;
      if (!card.text && !card.images.length && !card.videos.length) continue;
      const key = "x:" + post[2];
      items.set(key, {canonical_key:key, idempotency_key:key, post_url:"https://x.com"+link.pathname,
        text:card.text, published_at:card.published_at, images:card.images, videos:card.videos});
    }
    idle = previous === items.size ? idle + 1 : 0;
    if (items.size >= limit || idle >= 3 || profile?.[2]) break;
    await page.evaluate(() => window.scrollBy(0, window.innerHeight));
    await delay(1000);
  }
  return {items:[...items.values()], error:items.size ? null : "no_visible_x_posts"};
}

async function collectSocial(context, sourceUrl, limit) {
  const contract = contracts[platform];
  if (!contract || !hostnameAllowed(sourceUrl, contract.hosts)) {
    return { items: [], error: "hostname_not_allowed" };
  }
  const page = await context.newPage();
  try {
    await page.route("**/*", async (route) => {
      const type = route.request().resourceType();
      if (type === "media" || type === "font") return route.abort();
      return route.continue();
    });
    await boundedGoto(page, sourceUrl);
    const initialText = await page.locator("body").innerText({ timeout: 5000 }).catch(() => "");
    const initialHtml = await page.content();
    if (challenge(initialText, initialHtml)) return { items: [], error: "challenge_required" };
    if (/\/login|\/auth|sign in|log in|увійти|войти/i.test(`${page.url()} ${initialText.slice(0, 3000)}`)) {
      return { items: [], error: "login_required" };
    }
    if (platform === "x") return await visibleXPosts(page, sourceUrl, limit);
    for (let step = 0; step < 5; step++) {
      await page.evaluate(() => window.scrollBy(0, window.innerHeight * 2));
      await delay(750);
    }
    const rows = await page.locator("article, [role='article'], .feed-w, .post-card, [data-testid='post']")
      .evaluateAll((nodes) => nodes.map((node) => ({
        text: node.textContent?.trim() ?? "",
        time: node.querySelector("time")?.getAttribute("datetime") ?? "",
        links: Array.from(node.querySelectorAll("a[href]")).map((a) => a.href),
        images: Array.from(node.querySelectorAll("img[src]")).map((img) => img.src),
      }))).catch(() => []);
    const items = [];
    const seen = new Set();
    for (const row of rows) {
      const url = row.links.find((candidate) => hostnameAllowed(candidate, contract.hosts) && contract.identity.test(candidate));
      if (!url) continue;
      const match = url.match(contract.identity);
      const id = match?.[1];
      if (!id || seen.has(id)) continue;
      seen.add(id);
      items.push({
        canonical_key: `${contract.prefix}:${id}`,
        idempotency_key: `${contract.prefix}:${id}`,
        post_url: url,
        text: row.text,
        published_at: row.time,
        images: row.images.filter((candidate) => candidate.startsWith("https://")).slice(0, 8),
        videos: [],
      });
      if (items.length >= limit) break;
    }
    return { items, error: items.length === 0 ? "selector_regression" : null };
  } finally {
    await page.close();
  }
}

async function collectDsns(context, sourceUrl, limit) {
  let source;
  try { source = new URL(sourceUrl); } catch { return { items: [], error: "invalid_source_url" }; }
  if (!(source.hostname === "dsns.gov.ua" || source.hostname.endsWith(".dsns.gov.ua"))) {
    return { items: [], error: "hostname_not_allowed" };
  }
  const page = await context.newPage();
  try {
    await page.route("**/*", (route) => route.request().resourceType() === "media" ? route.abort() : route.continue());
    await boundedGoto(page, sourceUrl);
    const text = await page.locator("body").innerText({ timeout: 5000 }).catch(() => "");
    const html = await page.content();
    if (challenge(text, html)) return { items: [], error: "challenge_required" };
    const rows = await page.locator("article, .news-item, .item, .blog-item")
      .evaluateAll((nodes) => nodes.map((node) => ({
        text: node.textContent?.trim() ?? "",
        time: node.querySelector("time")?.getAttribute("datetime") ?? "",
        url: node.querySelector("a[href]")?.href ?? "",
        images: Array.from(node.querySelectorAll("img[src]")).map((img) => img.src),
      }))).catch(() => []);
    const items = [];
    const seen = new Set();
    for (const row of rows) {
      if (!row.url || !hostnameAllowed(row.url, [source.hostname]) || seen.has(row.url)) continue;
      seen.add(row.url);
      items.push({
        canonical_key: `dsns-browser:${row.url.split("#")[0]}`,
        idempotency_key: `dsns-browser:${row.url.split("#")[0]}`,
        post_url: row.url.split("#")[0], text: row.text, published_at: row.time,
        images: row.images.filter((candidate) => candidate.startsWith("https://")).slice(0, 8), videos: [],
      });
      if (items.length >= limit) break;
    }
    return { items, error: items.length === 0 ? "selector_regression" : null };
  } finally { await page.close(); }
}

async function failJob(db, row, error) {
  await db.query(
    "UPDATE argus_jobs SET status=CASE WHEN attempts>=max_attempts THEN 'dead_letter' ELSE 'retry' END, available_at=now()+make_interval(secs=>LEAST(3600,30*(2^LEAST(attempts,7)))),locked_at=NULL,locked_by=NULL,last_error=$2 WHERE id=$1",
    [row.id, error],
  );
  await db.query(
    "UPDATE argus_shadow_source_state SET last_status='failed',last_checked_at=now(),last_error=$2,claimed_at=NULL,claimed_by=NULL WHERE source_id=$1",
    [row.source_id, error],
  );
  await db.query(
    "INSERT INTO argus_shadow_reports(source_id,job_id,stage,status,error_code) VALUES($1,$2,'collect','failed',$3)",
    [row.source_id, row.id, error],
  );
  log("source_failed", { error_code: error });
}

async function main() {
  loadSecretEnv();
  if (mode !== "shadow") throw new Error("shadow_mode_required");
  if (!supported.has(platform)) throw new Error("unsupported_platform");
  const db = await connectDatabase();
  let browser;
  let context;
  try {
    const credential = cookieCredential();
    await db.query(
      "UPDATE argus_jobs j SET status=CASE WHEN attempts>=max_attempts THEN 'dead_letter' ELSE 'retry' END,available_at=now(),locked_at=NULL,locked_by=NULL,last_error='stale_collector_lock' FROM sources s JOIN platforms p ON p.id=s.platform_id WHERE j.source_id=s.id AND p.key=$1 AND j.job_type='collect_source' AND j.payload->>'mode'='shadow' AND j.status='processing' AND j.locked_at<now()-interval '15 minutes'",
      [platform],
    );
    browser = await chromium.launch({ headless: true });
    context = await browser.newContext({
      viewport: { width: 1280, height: 900 }, locale: "uk-UA", timezoneId: "Europe/Kyiv",
      userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36",
    });
    if (!credential.error) await context.addCookies(credential.cookies);
    log("started", { mode: "shadow", concurrency: 1 });
    const worker = process.env.ARGUS_WORKER_ID || `${platform}-shadow-vm`;
    const limit = platform === "x" ? integer("ARGUS_COLLECTOR_MAX_ITEMS", 100, 1, 1000) : integer("ARGUS_COLLECTOR_MAX_ITEMS", 20, 1, 50);
    while (!stopping.value) {
      const claimed = await db.query(
        "WITH picked AS (SELECT j.id,j.source_id,s.origin,s.url FROM argus_jobs j JOIN sources s ON s.id=j.source_id JOIN platforms p ON p.id=s.platform_id WHERE j.job_type='collect_source' AND p.key=$2 AND j.status IN ('pending','retry') AND j.payload->>'mode'='shadow' AND j.available_at<=now() ORDER BY j.priority DESC,j.created_at FOR UPDATE OF j SKIP LOCKED LIMIT 1) UPDATE argus_jobs j SET status='processing',locked_at=now(),locked_by=$1,attempts=attempts+1 FROM picked WHERE j.id=picked.id RETURNING j.id::text,picked.source_id::text,picked.origin,picked.url",
        [worker, platform],
      );
      if (claimed.rows.length === 0) { await delay(3000); continue; }
      const row = claimed.rows[0];
      if (credential.error) { await failJob(db, row, credential.error); continue; }
      let result;
      try {
        result = platform === "dsns-browser"
          ? await collectDsns(context, row.url, limit)
          : await collectSocial(context, row.url, limit);
      } catch { result = { items: [], error: "collection_failed" }; }
      if (result.error) { await failJob(db, row, result.error); continue; }
      for (const item of result.items) {
        item.origin = row.origin;
        await db.query(
          "INSERT INTO argus_jobs(job_type,source_id,payload,priority,idempotency_key) VALUES('shadow_normalize_post',$1,$2::jsonb,100,$3) ON CONFLICT(idempotency_key) DO NOTHING",
          [row.source_id, JSON.stringify(item), `shadow:normalize:${item.canonical_key}`],
        );
      }
      await db.query("UPDATE argus_jobs SET status='completed',completed_at=now(),locked_at=NULL,locked_by=NULL WHERE id=$1", [row.id]);
      await db.query("UPDATE argus_shadow_source_state SET last_status='ok',last_checked_at=now(),last_error=NULL,claimed_at=NULL,claimed_by=NULL WHERE source_id=$1", [row.source_id]);
      await db.query("INSERT INTO argus_shadow_reports(source_id,job_id,stage,status,observed_count) VALUES($1,$2,'collect','ok',$3)", [row.source_id, row.id, result.items.length]);
      log("source_complete", { items: result.items.length });
    }
  } finally {
    await context?.close().catch(() => {});
    await browser?.close().catch(() => {});
    await db.end().catch(() => {});
    log("stopped");
  }
}

main().catch((error) => {
  const known = new Set(["shadow_mode_required", "unsupported_platform", "database_configuration_invalid", "database_unavailable"]);
  const raw = String(error?.message ?? error);
  process.stderr.write(`${JSON.stringify({ component: "browser_collector", event: "fatal", platform, reason: known.has(raw) ? raw : "startup_failed" })}\n`);
  process.exitCode = 1;
});
