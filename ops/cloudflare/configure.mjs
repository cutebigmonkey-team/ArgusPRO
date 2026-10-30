import { readFileSync, writeFileSync } from 'node:fs';
const id = process.env.CLOUDFLARE_D1_DATABASE_ID;
if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(id ?? '') || /^0{8}-/.test(id))
  throw new Error('Set CLOUDFLARE_D1_DATABASE_ID to the dedicated prototype database ID');
const mode = process.argv[2];
if (!['enabled', 'disabled'].includes(mode)) throw new Error('Expected enabled or disabled');
const config = JSON.parse(readFileSync(new URL('./wrangler.json', import.meta.url)));
config.d1_databases[0].database_id = id;
config.vars.COLLECTION_ENABLED = String(mode === 'enabled');
writeFileSync(new URL('./wrangler.deploy.json', import.meta.url), JSON.stringify(config, null, 2));
console.log(`Prototype configuration: ${mode}; dedicated database configured.`);
