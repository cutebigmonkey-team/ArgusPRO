#!/usr/bin/env node
/** Ensure D1 database exists and write wrangler.deploy.toml with real database_id. */
import {readFile, writeFile} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const name = 'argus-password-auth';

function wrangler(args) {
  const result = spawnSync('npx', ['--yes', 'wrangler@4', ...args], {
    cwd: root,
    encoding: 'utf8',
    env: {...process.env, WRANGLER_SEND_METRICS: 'false'},
  });
  if (result.status !== 0) {
    process.stderr.write(result.stderr || result.stdout || 'wrangler failed\n');
    process.exit(result.status || 1);
  }
  return (result.stdout || '') + (result.stderr || '');
}

let listOut = wrangler(['d1', 'list', '--json']);
let databases = [];
try {
  databases = JSON.parse(listOut.trim().split('\n').filter(Boolean).at(-1) || '[]');
} catch {
  databases = [];
}
let db = databases.find((row) => row.name === name);
if (!db) {
  process.stderr.write(`creating D1 database ${name}\n`);
  const created = wrangler(['d1', 'create', name]);
  const match = created.match(/database_id\s*=\s*"([^"]+)"/i) || created.match(/([0-9a-f-]{36})/i);
  if (!match) {
    process.stderr.write('could not parse D1 database id\n');
    process.exit(1);
  }
  db = {name, uuid: match[1]};
}

const databaseId = db.uuid || db.id || db.database_id;
if (!databaseId) {
  process.stderr.write('D1 database id missing\n');
  process.exit(1);
}

const template = await readFile(path.join(root, 'wrangler.toml'), 'utf8');
const deploy = template.replace(
  /database_id = "[^"]+"/,
  `database_id = "${databaseId}"`,
);
await writeFile(path.join(root, 'wrangler.deploy.toml'), deploy);
process.stderr.write(`AUTH_DB database_id=${databaseId}\n`);
console.log(databaseId);
