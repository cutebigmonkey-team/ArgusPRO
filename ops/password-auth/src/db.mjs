/** Postgres when DATABASE_URL is set; otherwise in-memory PGlite for local/dev. */
import {readdir, readFile} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {PGlite} from '@electric-sql/pglite';
import pg from 'pg';

const databaseUrl = process.env.DATABASE_URL?.trim() ?? '';
const migrationsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../migrations');

let pool;
let local;

export function usingPostgres() {
  return databaseUrl !== '';
}

export async function sql(text, params = []) {
  if (databaseUrl !== '') {
    pool ??= new pg.Pool({connectionString: databaseUrl, max: 5});
    return (await pool.query(text, params)).rows;
  }
  local ??= startLocal().catch((error) => {
    local = undefined;
    throw error;
  });
  return (await (await local).query(text, params)).rows;
}

async function startLocal() {
  const db = new PGlite();
  const files = (await readdir(migrationsDir).catch(() => []))
    .filter((f) => f.endsWith('.sql'))
    .sort();
  for (const file of files) {
    await db.exec(await readFile(path.join(migrationsDir, file), 'utf8'));
  }
  return db;
}
