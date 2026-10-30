import { spawnSync } from 'node:child_process';
const token = process.env.ARGUS_CF_TOKEN;
if (!token || token.length < 32 || token.length > 128 || /[\r\n]/.test(token)) throw new Error('Invalid ARGUS_CF_TOKEN');
const result = spawnSync(process.execPath, ['node_modules/wrangler/bin/wrangler.js', 'secret', 'put', 'PROTOTYPE_TOKEN', '--config', 'wrangler.deploy.json'],
  { input: token + '\n', stdio: ['pipe', 'inherit', 'inherit'], env: process.env });
if (result.error || result.status !== 0) throw new Error('Secret installation failed');
