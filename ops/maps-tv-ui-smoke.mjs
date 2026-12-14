// Isolated UI checks. Run with node ops/maps-tv-ui-smoke.mjs and Playwright installed.
// Every browser request is intercepted. No remote streams, storage or application auth.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdir, readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
const playwright = createRequire(import.meta.url)('playwright');
const engine = process.env.BROWSER || 'chromium';
const frontend = process.env.ARGUS_FRONTEND || fileURLToPath(new URL('../frontend', import.meta.url));
const screenshots = process.env.CAPTURE_DIR;
const axePath = process.env.AXE_PATH;
const captureOnly = process.argv.includes('--capture-only');
if (screenshots) await mkdir(screenshots, {recursive: true});
if (captureOnly) assert(screenshots, 'Set CAPTURE_DIR with --capture-only');
const viewports = [[360,800],[390,844],[412,915],[768,1024],[1024,768],[1366,768],[1920,1080],[2560,1440],[3840,2160]];
const assets = new Set([
  'styles.css', 'archive.css', 'workspace.css', 'mobile.css', 'product-skin.css',
  'maps.css', 'maps.mjs', 'maps-catalog.mjs', 'maps-core.mjs',
  'television.css', 'television.mjs', 'tv-core.mjs', 'tv-player.mjs', 'tv-catalog.json',
]);
const browser = await playwright[engine].launch({
  executablePath: engine === 'chromium' ? process.env.CHROME_PATH : undefined,
  // Keep even background browser services behind the local discard port.
  proxy: {server: 'http://127.0.0.1:9'},
  ...(engine === 'firefox' ? {firefoxUserPrefs: {
    'app.update.enabled': false,
    'app.update.auto': false,
    'app.update.url': '',
    'app.normandy.enabled': false,
    'extensions.update.enabled': false,
    'extensions.systemAddon.update.enabled': false,
    'extensions.systemAddon.update.url': '',
    'media.gmp-manager.updateEnabled': false,
    'media.gmp-manager.url': '',
    'services.settings.server': '',
    'toolkit.telemetry.enabled': false,
    'network.captive-portal-service.enabled': false,
    'network.connectivity-service.enabled': false,
  }} : {}),
});
const errors = [];
const origin = 'http://127.0.0.1:47831';
// Firefox and WebKit reject local navigation before interception in offline mode.
// Send any unhandled request to the discard port on loopback, never a provider.
const context = await browser.newContext({timezoneId: 'UTC', serviceWorkers: 'block', offline: engine === 'chromium'});
let failOnce = false;
await context.route('**/*', async route => {
  const req = route.request(), url = new URL(req.url()), file = url.pathname.slice(1);
  if (url.origin !== origin) {
    if (req.resourceType() !== 'document') return route.abort();
    return route.fulfill({contentType: 'text/html', body:
      '<!doctype html><html lang="uk"><meta charset="utf-8"><body style="margin:0;display:grid;place-items:center;height:100vh;background:#1a2834;color:#bfcfdf;font:14px system-ui">Карта · ізольований тест</body></html>'});
  }
  if (file === 'maps' || file === 'tv') {
    const css = ['styles', 'archive', 'workspace', 'mobile', 'product-skin', file === 'tv' ? 'television' : 'maps'];
    return route.fulfill({contentType: 'text/html', body:
      '<!doctype html><html lang="uk" class="dark"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ARGUS UI</title>' +
      css.map(name => '<link rel="stylesheet" href="/' + name + '.css">').join('') +
      '<body class="cloud-authenticated"><div id="cloud-login" hidden></div><div id="app-root"><main class="dashboard-shell__main"></main></div></body></html>'});
  }
  if (!assets.has(file)) return route.abort();
  if (file === 'tv-catalog.json' && failOnce) {
    failOnce = false;
    return route.fulfill({status: 503, body: 'Unavailable'});
  }
  const path = join(frontend, ['styles.css', 'archive.css'].includes(file) ? 'web' : 'cloud', file);
  return route.fulfill({body: await readFile(path), contentType: file.endsWith('css') ? 'text/css' :
    file.endsWith('json') ? 'application/json' : 'text/javascript'});
});

async function mount(page, screen) {
  await page.goto(origin + '/' + screen);
  await page.evaluate(async name => {
    window.opened = [];
    window.open = (...args) => { window.opened.push(args); return null; };
    window.playback = {started: 0, stopped: 0, retried: 0};
    class MockPlayer {
      constructor({host, channel, onState}) {
        playback.started++;
        this.sources = channel.sources;
        host.textContent = 'Плеєр · ізольований тест';
        host.style.color = '#bfcfdf';
        onState({status: channel.status || 'UNKNOWN', reason: 'Тест без трансляції',
          sourceId: this.sources[0]?.id, lastSuccess: Date.parse('2026-01-10T11:30:00Z')});
      }
      retry() { playback.retried++; }
      setAudio(muted, volume) { playback.volume = volume; }
      qualities() { return []; }
      selectSource(id) { playback.source = id; }
      destroy() { playback.stopped++; }
    }
    const drive = {
      readTvHealth: async () => null,
      saveTvPreferences: async () => { throw new Error('private-backend-message'); },
      loadTvPreferences: async () => null,
    };
    window.ui = name === 'maps' ? (await import('/maps.mjs')).createMaps() :
      (await import('/television.mjs')).createTelevision(drive, {Player: MockPlayer, storageKey: 'test-tv'});
    await ui.mount(document.querySelector('main'));
  }, screen);
  if (screen === 'maps') await page.locator('.maps-notice').waitFor({state: 'hidden'});
}

async function checkLayout(page, screen) {
  const overflow = await page.evaluate(() => {
    return [...document.querySelectorAll('main, main section, main button, main a, .tv-tile, .tv-controls, .tv-wall, .maps-picker')]
      .filter(node => node.clientWidth && (node.scrollWidth > node.clientWidth + 1 ||
        node.getBoundingClientRect().right > innerWidth + 1 || node.getBoundingClientRect().left < -1))
      .map(node => node.className || node.tagName);
  });
  assert.deepEqual(overflow, [], screen + ' ' + page.viewportSize().width + ' overflow: ' + overflow.join());
}

async function checkAccessibility(page, screen) {
  if (!axePath) return;
  if (!await page.evaluate(() => Boolean(window.axe))) await page.addScriptTag({path: axePath});
  const issues = await page.evaluate(async () => {
    const audit = await window.axe.run('main', {
      runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']},
      iframes: false,
    });
    return audit.violations.map(item => [item.id, item.nodes.slice(0, 3).map(node => [node.target, node.failureSummary])]);
  });
  assert.deepEqual(issues, [], screen + ' accessibility: ' + JSON.stringify(issues));
}

async function checkMaps(page) {
  const items = page.locator('.maps-item');
  assert.equal(await items.count(), 9);
  await items.first().focus();
  await page.keyboard.press('End');
  assert(await items.last().evaluate(node => document.activeElement === node));
  await page.keyboard.press('ArrowUp');
  assert(await items.nth(7).evaluate(node => document.activeElement === node));
  await page.keyboard.press('Home');
  assert(await items.first().evaluate(node => document.activeElement === node));
  assert.equal(await page.evaluate(() => window.opened.length), 0);
  for (let i = 0; i < 9; i++) {
    await items.nth(i).click();
    assert.equal(await items.nth(i).getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('.maps-frame').count(), i < 6 ? 1 : 0);
    if (i < 6) assert.equal(await page.locator('.maps-frame').getAttribute('referrerpolicy'), 'no-referrer');
  }
  const opened = await page.evaluate(() => window.opened);
  assert.equal(opened.length, 3);
  assert(opened.every(([url, target, flags]) => url.startsWith('https://') && target === '_blank' && flags === 'noopener,noreferrer'));
  assert(await page.locator('.maps-fallback .maps-disclaimer').isVisible());
  await items.nth(2).click();
  await page.locator('.maps-frame').evaluate(frame => frame.dispatchEvent(new Event('error')));
  assert(await page.locator('.maps-fallback .maps-primary').isVisible());
  await page.locator('.maps-fallback button').click();
  assert.equal(await page.locator('.maps-frame').count(), 1);
  await page.locator('.maps-tools button').first().click();
  assert.equal(await page.locator('.maps-frame').count(), 1);
  await page.locator('.maps-options summary').click();
  await page.locator('.maps-theme [data-theme="light"]').click();
  assert.match(await page.locator('.maps-frame').getAttribute('src'), /mode=light/);
  await page.locator('.maps-notice').waitFor({state: 'hidden'});
  assert.match(await page.locator('.maps-checked').innerText(), /Київ/);
  await page.evaluate(() => Object.defineProperty(document, 'fullscreenEnabled', {value: false}));
  await page.locator('.maps-expand').click();
  assert(await page.locator('.maps-stage[aria-modal="true"]').isVisible());
  assert.equal(await page.locator('.maps-stage-name').innerText(), await page.locator('.maps-selected').innerText());
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.maps-stage[aria-modal="true"]').count(), 0);
  await page.setViewportSize({width: 360, height: 800});
  await page.locator('.maps-aside').waitFor({state: 'hidden'});
  await page.locator('.maps-collapse').click();
  await checkLayout(page, 'mobile map catalog');
  await page.keyboard.press('Escape');
  assert(!await page.locator('.maps-aside').isVisible());
  await page.locator('.maps-collapse').click();
  await items.first().click();
  assert(await page.locator('.maps-collapse').evaluate(node => node === document.activeElement));
  await page.evaluate(() => window.ui.clear());
  assert.equal(await page.locator('.maps-frame').count(), 0);
}

async function checkTV(page) {
  const search = page.locator('.tv-search');
  await page.setViewportSize({width: 360, height: 800});
  await page.locator('.tv-catalog-toggle').click();
  await checkLayout(page, 'mobile TV catalog');
  await page.keyboard.press('ArrowDown');
  assert(await page.locator('.tv-channel-select:visible').first().evaluate(node => document.activeElement === node));
  await page.keyboard.press('ArrowUp');
  assert(await search.evaluate(node => document.activeElement === node));
  await page.keyboard.press('Escape');
  assert(!await search.isVisible());
  await page.locator('.tv-catalog-toggle').click();
  await page.locator('.tv-channel-select').first().click();
  assert(!await search.isVisible());
  await page.setViewportSize({width: 1366, height: 768});
  for (const region of await page.locator('.tv-regions button').all()) {
    await region.click();
    assert.equal(await region.getAttribute('aria-pressed'), 'true');
  }
  await page.locator('.tv-reset').click();
  await page.locator('.tv-volume input').focus();
  await page.keyboard.press('ArrowRight');
  assert.equal(await page.evaluate(() => window.playback.volume), 51);
  await page.locator('.tv-controls button').filter({hasText: 'Оновити'}).first().click();
  assert.equal(await page.evaluate(() => window.playback.retried), 1);
  const source = page.locator('.tv-source').first();
  if (await source.count()) {
    await source.selectOption({index: 1});
    assert.equal(await page.evaluate(() => window.playback.source), await source.inputValue());
  }
  assert.equal(await page.locator('.tv-link').first().getAttribute('rel'), 'noopener noreferrer');
  await search.fill('  Суспільне  ');
  assert(await page.locator('.tv-channel:visible').count() > 0);
  const star = page.locator('.tv-channel:visible .tv-favorite').first();
  await star.click();
  assert(await star.evaluate(node => node === document.activeElement));
  await page.getByRole('button', {name: 'Обрані канали', exact: true}).click();
  assert.equal(await page.locator('.tv-channel:visible').count(), 1);
  await search.fill('неіснуючий тестовий канал');
  assert.equal(await page.locator('.tv-channel:visible').count(), 0);
  await page.locator('.tv-reset').click();
  assert.equal(await search.inputValue(), '');
  assert.match(await page.locator('.tv-last-success').first().innerText(), /13:30.*Київ/);
  const started = await page.evaluate(() => window.playback.started);
  await page.locator('.tv-layouts button[aria-pressed="true"]').click();
  assert.equal(await page.evaluate(() => window.playback.started), started);
  await page.locator('.tv-layouts [data-layout="4"]').click();
  await page.locator('.tv-add').first().click();
  await search.fill('Суспільне');
  await page.locator('.tv-channel-select:visible').first().click();
  assert.equal(await page.locator('.tv-tile.is-selected').getAttribute('data-slot'), '1');
  await page.locator('.tv-move').first().selectOption('2');
  await page.locator('.tv-controls [data-audio]:visible').first().click();
  assert.equal(await page.locator('[data-audio][aria-pressed=true]').count(), 1);
  await page.locator('.tv-mute').click();
  assert.equal(await page.locator('[data-audio][aria-pressed=true]').count(), 0);
  await page.locator('.tv-toolbar summary').click();
  await page.setViewportSize({width: 360, height: 800});
  await checkLayout(page, 'mobile TV presets');
  await page.setViewportSize({width: 1366, height: 768});
  await page.locator('input[placeholder="Назва конфігурації"]').fill('Тест');
  await page.getByRole('button', {name: 'Зберегти стіну'}).click();
  await page.locator('.tv-layouts [data-layout="1"]').click();
  await page.locator('.tv-toolbar select').selectOption('0');
  assert.equal(await page.locator('.tv-tile').count(), 4);
  await page.getByRole('button', {name: 'У хмару'}).click();
  assert.doesNotMatch(await page.locator('.tv-note').innerText(), /private-backend-message/);
  await page.evaluate(async () => { window.ui.clear(); await window.ui.mount(document.querySelector('main')); });
  assert.equal(await search.inputValue(), '');
  assert(await page.locator('.tv-channel:visible').count() > 5);
  for (const layout of [9,16]) {
    await page.locator('.tv-layouts [data-layout="' + layout + '"]').click();
    assert.equal(await page.locator('.tv-tile').count(), layout);
    for (const [width, height] of viewports) {
      await page.setViewportSize({width, height});
      await checkLayout(page, 'tv ' + layout);
    }
  }
  await page.evaluate(() => window.ui.clear());
  assert(await page.evaluate(() => playback.started === playback.stopped));
  failOnce = true;
  await mount(page, 'tv');
  await page.locator('.tv-retry').click();
  await page.locator('.tv-wall').waitFor();
  await page.evaluate(() => window.ui.clear());
}

try {
  for (const screen of ['maps', 'tv']) {
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    page.on('pageerror', err => errors.push(err.message));
    for (const [width, height] of viewports) {
      if (captureOnly && ![390,1366].includes(width)) continue;
      await page.setViewportSize({width, height});
      await mount(page, screen);
      if (screenshots && [390,1366].includes(width)) {
        await page.screenshot({path: join(screenshots, screen + '-' + width + '.png'), animations: 'disabled'});
      }
      if (!captureOnly) {
        await checkLayout(page, screen);
        if ([390,1366].includes(width)) await checkAccessibility(page, screen);
        await page.evaluate(() => { document.documentElement.className = 'light'; });
        await checkLayout(page, screen);
        if ([390,1366].includes(width)) await checkAccessibility(page, screen);
      }
      await page.evaluate(() => window.ui.clear());
    }
    if (!captureOnly) {
      await page.setViewportSize({width: 1366, height: 768});
      await mount(page, screen);
      await (screen === 'maps' ? checkMaps(page) : checkTV(page));
    }
    await page.close();
    console.log(engine, screen, captureOnly ? 'captured' : 'PASS (9 viewports, light and dark, interactions)');
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
