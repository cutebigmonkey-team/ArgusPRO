const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const {chromium} = require('playwright');

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, serviceWorkers: 'block'});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      assert.equal(url.origin, 'https://test.invalid');
      if (url.pathname === '/') {
        return route.fulfill({contentType:'text/html', body:`<!doctype html><html lang="uk"><meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/workspace.css">
          <link rel="stylesheet" href="/mobile.css"><link rel="stylesheet" href="/product-skin.css">
          <body class="cloud-authenticated"><div id="cloud-login" hidden></div>
          <div id="app-root"></div><script src="/app.js"></script></body></html>`});
      }
      const file = path.join(__dirname, '../build-cloud-site', url.pathname);
      const types = {'.wasm':'application/wasm', '.js':'text/javascript', '.mjs':'text/javascript', '.css':'text/css'};
      return fs.existsSync(file) ? route.fulfill({path:file, contentType:types[path.extname(file)]}) : route.fulfill({status:404});
    });
    await page.goto('https://test.invalid/#/');
    await page.clock.setFixedTime(new Date('2026-12-09T12:00:00Z'));
    await page.evaluate(async () => {
      const {createWorkspaceData} = await import('/workspace-data.mjs');
      const {startRuntimePerf} = await import('/runtime-perf.mjs');
      const items = ['2026-12-08','2026-12-09'].map(day => ({
        id:day, platform:'rss', origin:'general', published_at:day+'T12:00:00Z', text:day
      }));
      window.ArgusCloud = {
        authenticated:true, response:createWorkspaceData({items}), archiveSnapshot:() => ({phase:'ready'}),
        keywords:{selectedWord:() => '', mountSelect(){}},
        control:{preferences:() => ({pageSize:50}), translate:s => s, formatDate:s => s}
      };
      await window.ArgusModule();
      startRuntimePerf();
    });
    const cards = page.locator('[data-argus-post-id]');
    const button = page.locator('.argus-filter-fab');
    const modal = page.getByRole('dialog', {name:'Період публікації'});
    assert.equal(await cards.count(), 2);
    await button.tap();
    await modal.getByRole('button', {name:'2026-12-08',exact:true}).tap();
    await modal.getByRole('button', {name:'Застосувати'}).tap();
    await page.waitForFunction(() => document.querySelector('.argus-filter-fab').textContent.includes('2026-12-08'));
    assert.deepEqual(await cards.evaluateAll(nodes => nodes.map(n => n.dataset.argusPostId)), ['2026-12-08']);
    await button.tap();
    await modal.getByRole('button', {name:'2026-12-09',exact:true}).tap();
    await modal.getByRole('button', {name:'Закрити'}).tap();
    assert.equal(await cards.count(), 1);
    await button.tap();
    await modal.getByRole('button', {name:'Скинути'}).tap();
    assert.equal(await cards.count(), 2);
    assert.equal(await button.textContent(), 'Фільтр за датою');

    // Exercise the actual compiled cards, including the first, abbreviated
    // version of a publication rendered before the archive arrives.
    await page.evaluate(async () => {
      const {createPostReader} = await import('/post-reader.mjs');
      const {createWorkspaceData} = await import('/workspace-data.mjs');
      const item = {id:'ig:1',platform:'instagram',origin:'dsns',text:'Початок',
        text_may_be_truncated:true,source_name:'Тестова редакція',published_at:'2026-12-09T08:15:00Z'};
      const full = {...item, text:'Початок\\n<img onerror=alert(1)> ' + 'Дописи '.repeat(600) + 'Завершення',
        text_may_be_truncated:false,likes:0,url:'https://www.instagram.com/p/ExamplePost/?igsh=remove#preview'};
      // A checked journal page may also contain only a teaser. Its presence
      // must not suppress the lookup for a full copy in the archive.
      const state = {authenticated:true,loading:true,snapshot:{items:[]},tail:{entries:[{row:item}]}};
      window.historyReads=0;
      const reader = createPostReader(document.getElementById('app-root'),{
        state:()=>state, control:ArgusCloud.control, onClose(){}, drive:{},
        demandHistory(){
          window.historyReads++;
          window.deliverReaderPost=()=>{
            state.lookup=id=>id===full.id?full:undefined;
            reader.sync();
          };
        }
      });
      window.useCompactPost=()=>{
        state.lookup=()=>item;
        state.feed=[{...item,full_text:full.text,url:full.url}];
        reader.sync();
      };
      window.dropCompactPost=()=>{
        state.feed=[];
        state.lookup=()=>item;
        reader.sync();
      };
      ArgusCloud.response = createWorkspaceData({items:[item,{...item,id:'vk:2',origin:'general',platform:'vk',
        text:'Без адреси',text_may_be_truncated:false,url:'javascript:alert(1)'},
        {...item,id:'yandex:3',origin:'general',platform:'yandex',text:'Публікація для перевірки',
          text_may_be_truncated:false,url:'https://dzen.ru/a/public_test'}]});
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    const detail=page.locator('dialog.post-reader[open]');
    const source=detail.locator('a');
    const card=page.locator('[data-argus-post-id="ig:1"]');
    await card.locator('.post-card__text').tap({timeout:5000});
    assert.equal(await detail.count(),1);
    assert.equal(page.context().pages().length,1);
    assert.equal(await detail.locator('img').count(),0);
    assert.equal(await detail.locator('.post-reader__text').textContent(),'');
    assert.equal((await detail.textContent()).includes('Початок'),false);
    assert.equal(await detail.locator('.post-reader__text').getAttribute('aria-busy'),'true');
    await page.evaluate(()=>window.deliverReaderPost());
    assert.equal(await detail.locator('.post-reader__text').getAttribute('aria-busy'),'false');
    assert.equal(await detail.locator('img').count(),0);
    assert.match(await detail.locator('.post-reader__text').textContent(),/Завершення$/);
    const entire=await detail.locator('.post-reader__text').textContent();
    assert.ok(entire.length>4000);
    await page.evaluate(()=>window.dropCompactPost());
    assert.equal(await detail.locator('.post-reader__text').textContent(),entire);
    assert.equal(await source.getAttribute('href'),'https://www.instagram.com/p/ExamplePost/');
    assert.equal(await source.getAttribute('target'),'_blank');
    assert.equal(await source.getAttribute('rel'),'noopener noreferrer');
    assert.equal(await source.getAttribute('referrerpolicy'),'no-referrer');
    assert.equal(await detail.evaluate(el=>el.scrollWidth<=el.clientWidth),true);
    await page.keyboard.press('Escape');
    await detail.waitFor({state:'detached',timeout:3000});
    await page.locator('[data-argus-post-id="vk:2"] .post-reader-open').press('Enter',{timeout:5000});
    assert.equal(await detail.count(),1);
    assert.equal(await source.isVisible(),false);
    await detail.getByRole('button',{name:'Назад'}).tap();
    const yandexTab=page.locator('.source-tabs').getByRole('button',{name:'Yandex',exact:true});
    await yandexTab.tap({timeout:5000});
    const yandex=page.locator('[data-argus-post-id="yandex:3"]');
    await page.locator('.source-tabs__pill--active').filter({hasText:'Yandex'}).waitFor({timeout:5000});
    await yandex.waitFor({state:'visible',timeout:5000});
    assert.deepEqual(await cards.evaluateAll(nodes=>nodes.map(n=>n.dataset.argusPostId)),['yandex:3']);
    assert.equal(await yandex.locator('.post-card__platform-badge').textContent(),'Yandex');
    await yandex.locator('.post-reader-open').tap({timeout:5000});
    assert.equal(await detail.locator('.post-reader__platform').textContent(),'Yandex');
    assert.equal(await source.getAttribute('href'),'https://dzen.ru/a/public_test');
    await detail.getByRole('button',{name:'Назад'}).tap();
    await page.evaluate(()=>window.useCompactPost());
    const reads=await page.evaluate(()=>window.historyReads);
    await page.evaluate(()=>{history.replaceState(null,'','#/dsns');window.dispatchEvent(new PopStateEvent('popstate'));});
    await card.locator('.post-reader-open').tap({timeout:5000});
    assert.equal(await page.locator('.dsns-res-card a[target="_blank"]').count(),0);
    assert.equal(await detail.locator('.post-reader__text').textContent(),entire);
    assert.equal(await page.evaluate(()=>window.historyReads),reads);
    const content=detail.locator('.post-reader__content');
    assert.equal(await content.evaluate(el=>el.scrollHeight>el.clientHeight),true);
    await content.evaluate(el=>{el.scrollTop=el.scrollHeight;});
    assert.equal(await content.evaluate(el=>el.querySelector('.post-reader__text').getBoundingClientRect().bottom<=el.getBoundingClientRect().bottom+1),true);
    assert.equal(await source.getAttribute('href'),'https://www.instagram.com/p/ExamplePost/');
    await detail.getByRole('button',{name:'Закрити'}).tap();
    assert.equal(await detail.count(),0);
    assert.equal(new URL(page.url()).hash,'#/dsns');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1;});
