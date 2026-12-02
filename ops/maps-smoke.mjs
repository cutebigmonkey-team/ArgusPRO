/** Local Maps workspace smoke screenshots (fixture archive, no live Drive). */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const cloud = path.join(root, 'frontend/cloud');
const outDir = path.join(root, 'docs/maps-production-smoke');
fs.mkdirSync(outDir, {recursive: true});

const mime = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.wasm': 'application/wasm',
};

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  let rel = decodeURIComponent(url.pathname);
  if (rel === '/') rel = '/smoke.html';
  const file = path.normalize(path.join(cloud, rel.replace(/^\//, '')));
  if (!file.startsWith(cloud) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
    res.writeHead(404); res.end('missing'); return;
  }
  res.writeHead(200, {'content-type': mime[path.extname(file)] || 'application/octet-stream'});
  fs.createReadStream(file).pipe(res);
});

const fixtures = JSON.parse(fs.readFileSync(path.join(root, 'fixtures/posts.json'), 'utf8'));
const posts = Array.isArray(fixtures) ? fixtures : fixtures.posts || fixtures.items || [];
fs.writeFileSync(path.join(cloud, 'smoke.html'), `<!doctype html>
<html lang="uk"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; connect-src 'self' https://services.arcgisonline.com https://*.arcgisonline.com; img-src 'self' data: blob: https://services.arcgisonline.com https://*.arcgisonline.com; worker-src 'self' blob:; frame-src 'self' about: https://deepstatemap.live https://alerts.in.ua https://globalmap.io https://dimap.live https://mapa.ua https://bezsvitla.com.ua; base-uri 'none'; form-action 'none'; object-src 'none'">
<link rel="stylesheet" href="./maps.css">
<title>ARGUS Maps smoke</title>
<style>html,body,#root{height:100%;margin:0;background:#0d131d}#root{padding:8px}</style>
</head><body><div id="root"></div>
<script type="module">
import {createWorkspaceData} from './workspace-data.mjs';
import {createMaps} from './maps.mjs';
const snapshot={updated_at:new Date().toISOString(),items:${JSON.stringify(posts).replace(/</g,'\\u003c')}};
const response=createWorkspaceData(snapshot,null,[]);
window.ArgusCloud={authenticated:true,response:(path)=>response(path)};
localStorage.setItem('argus-maps-v1', JSON.stringify({mapId:'media',panelCollapsed:false,theme:'dark'}));
const maps=createMaps(null,{response:(path)=>response(path)});
await maps.mount(document.getElementById('root'));
window.__mapsReady=true;
</script></body></html>`);

await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const port = server.address().port;
const browser = await chromium.launch({headless: true, ...(process.env.CHROME_PATH ? {executablePath: process.env.CHROME_PATH} : {})});
try {
  for (const [name, viewport] of [['desktop', {width: 1440, height: 900}], ['mobile', {width: 390, height: 844}]]) {
    const page = await browser.newPage({viewport});
    page.setDefaultTimeout(60000);
    await page.goto(`http://127.0.0.1:${port}/`, {waitUntil: 'networkidle'});
    await page.waitForFunction(() => window.__mapsReady === true);
    await page.waitForSelector('.maplibregl-canvas',{timeout:20000}).catch(()=>{});
    await page.waitForTimeout(2000);
    // Prefer Media map already selected by default.
    await page.screenshot({path: path.join(outDir, `maps-${name}.png`), fullPage: false});
    // Open DeepState entry to show catalog / external embed path.
    await page.getByRole('button', {name: 'DeepStateMap'}).click();
    await page.waitForTimeout(1500);
    await page.screenshot({path: path.join(outDir, `maps-${name}-deepstate.png`), fullPage: false});
    await page.close();
  }
  console.log('Wrote screenshots to', outDir);
} finally {
  await browser.close();
  server.close();
  try { fs.unlinkSync(path.join(cloud, 'smoke.html')); } catch {}
}
