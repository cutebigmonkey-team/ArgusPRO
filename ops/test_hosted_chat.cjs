const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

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
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<main></main><script type="module" src="/workspace.mjs"></script>'});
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
    await field.fill('Другий запит');
    await page.getByRole('button',{name:'Надіслати',exact:true}).click();
    await page.waitForFunction(()=>window.sent?.length===3);
    assert.deepEqual(await page.evaluate(()=>window.sent.map(m=>m.content)),['Перший запит','Результат тесту','Другий запит']);
    assert.doesNotMatch(await page.locator('body').innerText(),/Claude|Haiku|Anthropic/i);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
