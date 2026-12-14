// Exercise the compiled workspace with the local sample in site.cjs.
// Run after packaging, e.g. node ops/ui-qa/feed-layout.cjs chromium.
const {launch, pageFor, visit} = require('./site.cjs');
const assert = require('node:assert/strict');
const path = require('node:path');
const engine = process.argv[2] || 'chromium';

async function main() {
  const browser = await launch(engine);
  try {
    const {page, info} = await pageFor(browser, path.resolve(__dirname, '../../build-cloud-site'));
    page.setDefaultTimeout(12000);
    const frames = () => page.evaluate(() => new Promise(resolve =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    await visit(page, '/');
    await page.waitForSelector('.post-list .post-card');
    const rows = page.locator('.post-list > .post-card');
    const ids = () => rows.evaluateAll(nodes => nodes.map(n => n.dataset.argusPostId));
    const order = await ids();
    assert.equal(order.length, 50);
    const first = await rows.first().elementHandle();
    const requests = info.calls.filter(p => p.endsWith('/recent-feed')).length;
    const cards = page.getByRole('radio', {name:'Картки'});
    const list = page.getByRole('radio', {name:'Список'});
    assert(await list.isChecked());
    await list.press('ArrowRight');
    await frames();
    assert(await cards.isChecked());
    assert.deepEqual(await ids(), order);
    assert(await first.evaluate(el => el.isConnected));
    assert.equal(info.calls.filter(p => p.endsWith('/recent-feed')).length, requests);
    assert.equal(await rows.first().evaluate(el => el.offsetTop === el.nextElementSibling.offsetTop), true);
    await page.setViewportSize({width:360, height:800});
    await frames();
    assert(!await page.locator('.feed-view').isVisible());
    assert(await rows.first().evaluate(el => el.offsetTop < el.nextElementSibling.offsetTop));
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.setViewportSize({width:1366,height:768});
    await list.check();
    assert(await rows.first().evaluate(el => el.offsetTop < el.nextElementSibling.offsetTop));
    await cards.check();
    await rows.first().locator('.post-reader-open').press('Enter');
    await page.locator('dialog.post-reader[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('dialog.post-reader[open]').waitFor({state:'detached'});
    const platform = page.locator('.source-tabs__pill[data-platform="facebook"]');
    await platform.press('Enter');
    // The fixture has a recent page but intentionally has no archived
    // history. Wait for the empty state after the platform preview.
    await page.locator('.source-tabs__pill[data-platform="facebook"][aria-pressed=true]').waitFor();
    await page.locator('.query-state').filter({hasText:'Немає постів'}).waitFor();
    await frames();
    assert(await platform.evaluate(el => el === document.activeElement));
    assert(await cards.isChecked());
    await page.reload();
    await visit(page, '/dsns');
    await page.waitForSelector('.dsns-res-card');
    const select = page.locator('.dsns-feed-unit');
    await select.focus();
    // Select by index to exercise the asynchronous redraw without a browser-native menu.
    await select.selectOption({index:1});
    await page.waitForSelector('.dsns-feed-count');
    await frames();
    assert(await select.evaluate(el => el === document.activeElement));
    assert.deepEqual(info.errors, []);
    assert.deepEqual(info.unexpected, []);
    console.log(engine, 'PASS: keyboard, focus, card order, DOM reuse, request count, responsive layout and reader');
  } finally { await browser.close(); }
}
main().catch(error => {console.error(error); process.exitCode = 1;});
