#!/usr/bin/env node
/**
 * Secure local/deploy helper: read a temporary password from stdin (no echo in TTY),
 * store only the scrypt hash for Franchuk, never print the password.
 *
 * Usage:
 *   ARGUS_AUTH_DATA_DIR=/secure/path node scripts/set-temp-password.mjs
 *   printf '%s' "$TEMP_PASSWORD" | node scripts/set-temp-password.mjs
 */
import readline from 'node:readline';
import {stdin as input, stdout as output, stderr} from 'node:process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {mkdir} from 'node:fs/promises';
import {AuthStore} from '../src/store.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const dataDir = process.env.ARGUS_AUTH_DATA_DIR || path.resolve(root, '../../../.secrets/password-auth');

async function readPassword() {
  if (!input.isTTY) {
    const chunks = [];
    for await (const chunk of input) chunks.push(chunk);
    return Buffer.concat(chunks).toString('utf8').replace(/\r?\n$/, '');
  }
  return await new Promise((resolve, reject) => {
    stderr.write('Тимчасовий пароль Franchuk (не відображається): ');
    const rl = readline.createInterface({input, output: stderr, terminal: true});
    input.setRawMode?.(true);
    let value = '';
    const onData = (char) => {
      if (char === '\n' || char === '\r' || char === '\u0004') {
        input.off('data', onData);
        input.setRawMode?.(false);
        rl.close();
        stderr.write('\n');
        resolve(value);
      } else if (char === '\u0003') {
        reject(new Error('cancelled'));
      } else if (char === '\u007f') {
        value = value.slice(0, -1);
      } else {
        value += char;
      }
    };
    input.on('data', onData);
  });
}

await mkdir(dataDir, {recursive: true, mode: 0o700});
const store = await new AuthStore(path.join(dataDir, 'users.json')).load();
const password = await readPassword();
try {
  const result = await store.setTempPassword('Franchuk', password);
  stderr.write(`OK: хеш збережено для ${result.username}. must_change=true, expires=${result.temp_expires}\n`);
  stderr.write(`Файл: ${path.join(dataDir, 'users.json')} (лише хеш/сіль, режим 600).\n`);
} catch (error) {
  stderr.write('Не вдалося зберегти хеш (' + error.message + '). Пароль не виведено.\n');
  process.exitCode = 1;
}
