const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

function luminance(rgb) {
  const weights = [0.2126, 0.7152, 0.0722];
  return rgb.match(/\d+/g).slice(0, 3).reduce((sum, byte, i) => {
    const s = Number(byte) / 255;
    const linear = s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    return sum + weights[i] * linear;
  }, 0);
}

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
  try {
    const page = await browser.newPage({viewport:{width:440,height:900}});
    const modules = {
      '/workspace.mjs': 'window.ArgusCloud={control:{mount(){}},logout(){}};',
      '/drive.mjs': `export const supportsHostedClaude=()=>true;
        export const emptyArchive=()=>({items:[]});
        export async function askHaiku(messages){window.sent=messages;return {answer:'Результат тесту'};}`,
      '/workspace-data.mjs': 'export const toPost=value=>value;'
    };
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      assert.equal(url.hostname,'argus-test.invalid');
      const styles = ['/styles.css', '/archive.css', '/workspace.css', '/mobile.css', '/product-skin.css'];
      if (url.pathname === '/') {
        const links = styles.map(href => `<link rel="stylesheet" href="${href}">`).join('');
        return route.fulfill({contentType:'text/html', body:`<!doctype html>
          <meta name="viewport" content="width=device-width,initial-scale=1">${links}
          <body class="cloud-authenticated"><div id="cloud-login" hidden></div>
          <div id="app-root"><div class="dashboard-shell"><div class="dashboard-shell__wrapper">
          <main class="dashboard-shell__main"></main></div></div></div>
          <script type="module" src="/workspace.mjs"></script>`});
      }
      if (styles.includes(url.pathname)) {
        const directory = ['/styles.css', '/archive.css'].includes(url.pathname) ? 'web' : 'cloud';
        return route.fulfill({contentType:'text/css', path:path.join(__dirname, '../frontend', directory, url.pathname)});
      }
      if(url.pathname==='/argus-ai.mjs')return route.fulfill({contentType:'text/javascript',path:path.resolve(__dirname,'../frontend/cloud/argus-ai.mjs')});
      if(Object.hasOwn(modules,url.pathname))return route.fulfill({contentType:'text/javascript',body:modules[url.pathname]});
      return route.fulfill({status:404});
    });
    await page.goto('https://argus-test.invalid/');
    await page.evaluate(async()=>{await import('/argus-ai.mjs');await ArgusCloud.mountAi(document.querySelector('main'));});
    assert.equal(await page.locator('textarea').count(),1);
    const field=page.getByRole('textbox',{name:'Запит до ARGUS AI'});
    await field.fill('Перший запит');
    await field.press('Enter');
    await page.getByText('Результат тесту',{exact:true}).waitFor();
    for (const dark of [false, true]) {
      await page.evaluate(dark => document.documentElement.classList.toggle('dark', dark), dark);
      for (const width of [320, 390, 768, 1280]) {
        await page.setViewportSize({width, height: 900});
        const view = await page.evaluate(() => {
          const $ = selector => document.querySelector(selector);
          const color = (selector, property) => getComputedStyle($(selector))[property];
          const surfaces = ['.rag-user', '.rag-search-options'];
          return {
            surfaces: surfaces.map(selector => color(selector, 'backgroundColor')),
            text: [color('.rag-user p', 'color'), color('.rag-search-options summary span', 'color')],
            actionHeight: $('.rag-user .rag-message-actions button').getBoundingClientRect().height,
            centerWidth: $('.rag-center').getBoundingClientRect().width,
          };
        });
        for (const [i, surface] of view.surfaces.entries()) {
          const values = [luminance(surface), luminance(view.text[i])].sort((a,b) => a-b);
          assert.ok((values[1]+0.05)/(values[0]+0.05) >= 4.5, 'chat text contrast');
        }
        assert.ok(view.centerWidth <= width, 'conversation fits viewport');
        if (width <= 800) assert.ok(view.actionHeight >= 44, 'mobile action target');
      }
    }
    await field.fill('Другий запит');
    await page.getByRole('button',{name:'Надіслати',exact:true}).click();
    await page.waitForFunction(()=>window.sent?.length===3);
    assert.deepEqual(await page.evaluate(()=>window.sent.map(m=>m.content)),['Перший запит','Результат тесту','Другий запит']);
    assert.doesNotMatch(await page.locator('body').innerText(),/Claude|Haiku|Anthropic/i);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
