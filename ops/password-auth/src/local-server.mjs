#!/usr/bin/env node
/** Local / deployable Node entry. Secrets come from environment only. */
import http from 'node:http';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {AuthStore} from './store.mjs';
import {DriveReader, FixtureDriveReader} from './drive.mjs';
import {createHandler} from './handler.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const dataDir = process.env.ARGUS_AUTH_DATA_DIR || path.resolve(root, '../../../.secrets/password-auth');
const port = Number(process.env.PORT || 8788);
const host = process.env.HOST || '127.0.0.1';
const allowed = (process.env.ARGUS_ALLOWED_ORIGINS || 'http://127.0.0.1:4173,http://localhost:4173,https://argusnews.online')
  .split(',').map(s => s.trim()).filter(Boolean);
const secureCookies = process.env.ARGUS_SECURE_COOKIES !== '0';

await mkdir(dataDir, {recursive: true, mode: 0o700});
const store = await new AuthStore(path.join(dataDir, 'users.json')).load();

let drive = null;
if (process.env.ARGUS_DRIVE_OAUTH && process.env.ARGUS_DRIVE_FOLDER_ID) {
  drive = new DriveReader({
    oauth: process.env.ARGUS_DRIVE_OAUTH,
    folderId: process.env.ARGUS_DRIVE_FOLDER_ID,
  });
} else {
  const fixtures = path.join(root, '../fixtures');
  drive = await new FixtureDriveReader(fixtures, process.env.ARGUS_DRIVE_FOLDER_ID || 'fixture-folder').load();
  console.error('password-auth: using fixture Drive reader (no ARGUS_DRIVE_OAUTH)');
}

const handle = createHandler({
  store,
  drive,
  sessionSecret: process.env.ARGUS_SESSION_SECRET || randomDevSecret(),
  allowedOrigins: allowed,
  bootstrapToken: process.env.ARGUS_BOOTSTRAP_TOKEN || '',
  secureCookies: secureCookies && host !== '127.0.0.1',
});

function randomDevSecret() {
  return 'dev-only-' + Math.random().toString(36).slice(2) + Date.now().toString(36);
}

const server = http.createServer(async (req, res) => {
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = Buffer.concat(chunks);
    const request = new Request('http://' + host + ':' + port + req.url, {
      method: req.method,
      headers: req.headers,
      body: ['GET', 'HEAD'].includes(req.method) ? undefined : body,
    });
    const response = await handle(request);
    res.writeHead(response.status, Object.fromEntries(response.headers));
    const buf = Buffer.from(await response.arrayBuffer());
    res.end(buf);
  } catch (error) {
    console.error('password-auth request failed:', error.name);
    res.writeHead(500, {'Content-Type': 'application/json', 'Cache-Control': 'no-store'});
    res.end(JSON.stringify({error: 'Серверна помилка.'}));
  }
});

server.listen(port, host, () => {
  console.error(`password-auth listening on http://${host}:${port}`);
});
