// Run after ops/package_cloud.py. All navigation and data are intercepted locally.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const engines = require('playwright');

// Set FEED_MATRIX=1 to exercise both colour schemes on each target viewport.
async function checkLayout(page, selectors) {
  if (process.env.FEED_MATRIX !== '1') return;
  const previous = page.viewportSize();
  const sizes = [[360,800],[390,844],[412,915],[768,1024],[1024,768],[1366,768],
    [1920,1080],[2560,1440],[3840,2160]];
  for (const [width,height] of sizes) {
    await page.setViewportSize({width,height});
    for (const dark of [true,false]) {
      const failures = await page.evaluate(({dark,selectors})=>{
        document.documentElement.classList.toggle('dark',dark);
        return selectors.filter(selector=>{
          const el = document.querySelector(selector);
          if (!el) return true;
          const bounds = el.getBoundingClientRect();
          return bounds.width < 1 || bounds.left < -1 || bounds.right > innerWidth+1 ||
            el.scrollWidth > el.clientWidth+1;
        });
      },{dark,selectors});
      assert.deepEqual(failures,[],`Horizontal overflow or missing control at ${width}×${height}, dark=${dark}: ${failures}`);
    }
  }
  await page.setViewportSize(previous);
}

async function run() {
  const engine = process.env.BROWSER || 'chromium';
  const browser = await engines[engine].launch(engine === 'chromium' ? {executablePath:process.env.CHROME_PATH} : {});
  const errors = [];
  try {
    const page = await browser.newPage({viewport:{width:1366,height:768},serviceWorkers:'block',timezoneId:'UTC'});
    page.setDefaultTimeout(15000);
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== 'https://feed.invalid') {
        errors.push('Unexpected external request');
        return route.abort();
      }
      if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:`<!doctype html>
        <html lang="uk"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
        ${['styles','archive','workspace','mobile','product-skin','control-center'].map(name=>'<link rel="stylesheet" href="/'+name+'.css">').join('')}
        <body class="cloud-authenticated"><div id="cloud-login" hidden></div>
        <div id="app-root"></div><script src="/app.js"></script></body></html>`});
      const file = path.join(__dirname,'../build-cloud-site',url.pathname);
      const types = {'.wasm':'application/wasm','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.svg':'image/svg+xml'};
      return fs.existsSync(file) ? route.fulfill({path:file,contentType:types[path.extname(file)]}) : route.fulfill({status:404});
    });
    await page.goto('https://feed.invalid/#/');
    await page.clock.setFixedTime(new Date('2026-12-14T12:34:56Z'));
    await page.evaluate(async () => {
      const {createWorkspaceData} = await import('/workspace-data.mjs');
      const {createPostReader} = await import('/post-reader.mjs');
      const {startRuntimePerf} = await import('/runtime-perf.mjs');
      const items = Array.from({length:54},(_,i)=>({
        id:'test'+i,source_name:i===1?'Тестова служба':'Джерело '+i,platform:i===0?'instagram':'rss',
        origin:i===1||i===2?'dsns':'general',region:'Тестова область',
        text:i===0?'Тест '.repeat(600)+'Кінець':i===1?'=1+1':i===2?'Пошук за словом':'Тест '+i,
        source_id:'s'+i,likes:0,shares:5,views:21,
        published_at:new Date(Date.parse(i===2?'2026-12-13T10:00:00Z':'2026-12-14T10:00:00Z')-i*1000).toISOString(),
        url:i===0?'https://www.instagram.com/p/Test123/?utm_source=sample':''
      }));
      const snapshot = {items};
      const read = createWorkspaceData(snapshot,null,[{
        id:'s1',name:'Тестова служба',origin:'dsns',platform:'rss',references:[{sheet:'ДСНС ресурси',cell:'C9'}]
      }]);
      window.qa = {attempts:0,offline:true,copied:[]};
      Object.defineProperty(navigator,'clipboard',{value:{async writeText(text){
        if (qa.denied) throw new Error('Denied');
        qa.copied.push(text);
      }}});
      const control = {preferences:()=>({pageSize:50,timezone:'Europe/Kyiv'}),translate:s=>s,formatDate:s=>s};
      window.ArgusCloud = {authenticated:true,archiveSnapshot:()=>({phase:'ready'}),control,
        keywords:{selectedWord:()=>'',mountSelect(select){select.add(new Option('Усі',''));}},
        response(url) {
          if (url.includes('&cursor=')) {
            qa.attempts++;
            if (qa.offline) return JSON.stringify({status:503,body:{}});
          }
          if (qa.failExport && url.startsWith('/api/posts?origin=dsns&view=resources')) {
            return JSON.stringify({status:503,body:{}});
          }
          return read(url);
        }};
      createPostReader(document.getElementById('app-root'),{
        state:()=>({authenticated:true,snapshot}),drive:{},control,demandHistory(){},onClose(){}
      });
      await window.ArgusModule();
      startRuntimePerf();
    });
    const home = page.locator('article.post-card');
    assert.equal(await home.count(),50);
    assert.match(await page.locator('.page-summary').textContent(),/14:34:56/);
    await checkLayout(page,['main','.source-tabs','.post-card','.post-card__stats','.keyword-tools','.topbar']);
    const open = home.first().locator('.post-reader-open');
    await open.press('Enter');
    const dialog = page.locator('dialog.post-reader[open]');
    await checkLayout(page,['.post-reader__content','.post-reader__actions','.post-reader__text','.post-reader__panel > footer']);
    await dialog.getByRole('button',{name:'Копіювати текст'}).click();
    await dialog.getByRole('button',{name:'Копіювати посилання'}).click();
    assert.deepEqual(await page.evaluate(()=>qa.copied),['Тест '.repeat(600)+'Кінець','https://www.instagram.com/p/Test123/']);
    await page.evaluate(()=>qa.denied=true);
    await dialog.getByRole('button',{name:'Копіювати текст'}).click();
    assert.match(await dialog.locator('.post-reader__feedback').textContent(),/Не вдалося/);
    await page.keyboard.press('Escape');
    assert.equal(await open.evaluate(el=>document.activeElement===el),true);
    await home.nth(1).locator('.post-reader-open').click();
    assert.equal(await dialog.locator('.post-reader__copy-link').isVisible(),false);
    await page.keyboard.press('Escape');
    const platform = page.getByRole('group',{name:'Платформа'});
    await platform.getByRole('button',{name:'Instagram'}).press('Enter');
    assert.equal(await home.count(),1);
    assert.equal(await page.locator('.source-tabs [aria-pressed=true]').innerText(),'Instagram');
    await platform.getByRole('button',{name:'Усі',exact:true}).press('Enter');
    await page.locator('.post-list__footer').scrollIntoViewIfNeeded();
    const retry = page.locator('.feed-retry');
    await retry.waitFor();
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    assert.equal(await page.evaluate(()=>qa.attempts),1);
    await page.evaluate(()=>qa.offline=false);
    await retry.press('Enter');
    assert.equal(await home.count(),54);
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.argusPostId),'test51');

    await page.setViewportSize({width:360,height:800});
    await page.locator('.argus-tabbar a[href="#/dsns"]').click();
    const cards = page.locator('article.dsns-res-card');
    await cards.first().waitFor();
    assert.equal(await cards.count(),2);
    assert.equal(await page.locator('.dsns-res-card__media--text').count(),0);
    await checkLayout(page,['main','.dsns-feed-tools','.dsns-res-grid','.dsns-res-card','.dsns-res-card__stats','.topbar']);
    const input = page.getByRole('textbox',{name:'Пошук'});
    await input.fill('словом');
    await page.waitForFunction(()=>document.querySelectorAll('article.dsns-res-card').length===1);
    assert.equal(await input.evaluate(el=>document.activeElement===el),true);
    assert.equal(await cards.first().getAttribute('data-argus-post-id'),'test2');
    await input.fill('');
    await cards.nth(1).waitFor();
    const unit = page.getByRole('combobox',{name:'Підрозділ'});
    await unit.selectOption('unit-9');
    assert.equal(await cards.count(),1);
    assert.equal(await cards.first().getAttribute('data-argus-post-id'),'test1');
    await unit.selectOption('all');
    assert.equal(await cards.count(),2);
    await page.locator('.argus-filter-fab').click();
    await page.locator('#feed-period').click();
    const calendar = page.locator('.feed-period-dialog');
    await calendar.getByRole('button',{name:'2026-12-14'}).click();
    await calendar.getByRole('button',{name:'Застосувати'}).click();
    assert.equal(await cards.count(),1);
    await page.locator('.dsns-feed-dismiss').click();
    await page.evaluate(()=>qa.failExport=true);
    await page.getByRole('button',{name:'Експорт'}).click();
    assert.match(await page.locator('.dsns-feed-export-status').textContent(),/Не вдалося/);
    await page.evaluate(()=>qa.failExport=false);
    const pending = page.waitForEvent('download');
    await page.getByRole('button',{name:'Експорт'}).click();
    const csv = fs.readFileSync(await (await pending).path(),'utf8');
    assert.match(csv,/"'=1\+1"/);
    assert.equal(csv.includes('Пошук за словом'),false);
    assert.equal(await cards.locator('.dsns-res-card__text').textContent(),'=1+1');
    await page.locator('.argus-filter-fab').click();
    await page.locator('#feed-period').click();
    await calendar.getByRole('button',{name:'Скинути'}).click();
    await platform.getByRole('button',{name:'Facebook'}).click();
    assert.equal(await cards.count(),0);
    await platform.getByRole('button',{name:'Усі',exact:true}).click();
    await page.locator('.dsns-feed-dismiss').click();
    assert.equal(await cards.count(),2);
    assert.equal(await page.locator('main').evaluate(el=>el.scrollWidth<=el.clientWidth),true);
    assert.deepEqual(errors,[]);
    console.log(engine+' feed readiness passed');
  } finally { await browser.close(); }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
