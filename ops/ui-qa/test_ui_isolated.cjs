// Run after a cloud WASM build. No server and no live credentials required.
// NODE_PATH=... CHROME_PATH=... node ops/ui-qa/test_ui_isolated.cjs [repo-root]
// UI_BROWSER=firefox|webkit for other engines. ffmpeg is optional for the MP4
// fixture in engines that can play H.264 but cannot record MP4 themselves.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const playwright = require('playwright');

const root = path.resolve(process.argv[2] || path.join(__dirname,'../..'));
const cloud = path.join(root,'frontend/cloud');
const web = path.join(root,'frontend/web');
const wasm = process.env.ARGUS_WASM_DIR || web;
const bundle = new Map(['app.js','app.wasm'].map(file=>[file,fs.readFileSync(path.join(wasm,file))]));
const base = 'https://argus-ui.invalid/';
const style = ['control-center.css','rag-chat.css','maps.css','television.css'];
const markup = fs.readFileSync(path.join(cloud,'workspace.html'),'utf8')
  .replace(/<script src="\.\/config.js"><\/script>/,'')
  .replace('<script src="./workspace.mjs" type="module"></script>',[
    ...style.map(file=>'<link rel="stylesheet" href="./'+file+'">'),
    '<script src="./app.js"></script><script src="./ui-fixture.mjs" type="module"></script>'
  ].join(''));
const channels = ['Україна','Європа','США'].map((region,i)=>({
  id:'tv-'+i,name:'Тест '+i,region,language:'Українська',country:region,officialUrl:'https://example.invalid/',
  sources:['primary','backup'].map(id=>({id,type:'hls',url:'https://example.invalid/'+id,
    permission:'official-embed',evidenceUrl:'https://example.invalid/'}))
}));
const keywords = `
  export async function readKeywords(){return structuredClone(qa.words);}
  export async function writeKeyword(id,word){
    if(qa.failed==='write')throw Object.assign(new Error('Тест доступу'),{status:403});
    id ||= 'w'+(qa.words.length+1);
    qa.words=qa.words.filter(item=>item.id!==id);
    if(word!==null)qa.words.push({id,word});
    return {id,word};
  }`;
const mime = {'.mjs':'text/javascript','.js':'text/javascript','.wasm':'application/wasm','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.webmanifest':'application/manifest+json'};
async function intercept(route){
  const req = route.request(), url = new URL(req.url());
  if(url.origin!==new URL(base).origin){
    // Map frames and links resolve to a local marker. No request is forwarded.
    if(req.resourceType()==='document')return route.fulfill({contentType:'text/html',body:'<title>Test</title>'});
    return route.abort();
  }
  const name = url.pathname.slice(1);
  if(!name)return route.fulfill({contentType:'text/html; charset=utf-8',body:markup});
  if(name==='drive.mjs')return route.fulfill({contentType:'text/javascript',body:keywords});
  if(name==='tv-catalog.json')return route.fulfill({json:{format:'argus-tv-catalog-v1',channels}});
  if(!/^(icons\/)?[\w.-]+$/.test(name) || ['workspace.mjs','config.js','sw.js','app.mjs'].includes(name))return route.abort();
  if(bundle.has(name))return route.fulfill({contentType:mime[path.extname(name)],body:bundle.get(name)});
  const dir=name==='ui-fixture.mjs'?__dirname:
    /^(icons\/|styles.css|archive.css|login-theme.js|login-scene.css)/.test(name)?web:cloud;
  const file=path.join(dir,name),contentType=mime[path.extname(file)];
  if(!contentType||!fs.existsSync(file))return route.abort();
  return route.fulfill({contentType,path:file});
}
const browserName=process.env.UI_BROWSER||'chromium';
const results=[];
const byLabel=(page,name)=>page.getByLabel(name,{exact:true});
const button=(page,name)=>page.getByRole('button',{name,exact:true});
const visible=loc=>loc.waitFor({state:'visible'});
const hidden=loc=>loc.waitFor({state:'hidden'});
const count=async(loc,n)=>{
  if(n)await visible(loc.nth(n-1));
  await hidden(loc.nth(n));
  assert.equal(await loc.count(),n);
};
const reloaded=async page=>{await page.reload();await page.waitForFunction(()=>window.qa?.ready);};
async function run(browser,id,route,action){
  if(process.env.UI_ONLY&&!new RegExp(process.env.UI_ONLY).test(id))return;
  if(process.env.UI_DEBUG)console.error('BEGIN',id);
  const context=await browser.newContext({serviceWorkers:'block',viewport:{width:1440,height:960},locale:'uk-UA',timezoneId:'UTC'});
  const errors=[];
  try {
    // WebKit also routes blob: under '**/*'. Keep generated media in-browser.
    await context.route(/^https?:\/\//i,intercept);
    const page=await context.newPage();
    page.on('pageerror',e=>errors.push(e.message));
    page.on('dialog',dialog=>dialog.accept());
    page.setDefaultTimeout(Number(process.env.UI_TIMEOUT)||4000);
    if(id.endsWith('.period'))await page.clock.setFixedTime(new Date('2026-12-14T12:00:00Z'));
    await page.goto(base+route);
    await page.waitForFunction(()=>window.qa?.ready);
    const outcome=await action(page,context);
    assert.deepEqual(errors,[]);
    results.push({id,status:outcome==='UNSUPPORTED'?'NOT TESTED':'PASS'});
  }catch(err){
    const reason=[...errors,err.message].join(' · ').slice(0,950);
    console.error(id,reason);
    results.push({id,status:'FAIL',reason});
  }finally{await context.close();}
}

async function suite(browser){
  const test=run.bind(null,browser);
  await test('login.theme','?login',async p=>{
    const theme=p.locator('#login-theme');
    await theme.click();
    assert.equal(await theme.getAttribute('aria-pressed'),'true');
    await reloaded(p);
    assert(await p.locator('html').evaluate(el=>el.classList.contains('dark')));
    await theme.click();
    assert.equal(await theme.getAttribute('aria-pressed'),'false');
  });
  for(const mode of ['reset','register']){
    await test('account.'+mode,'?login',async p=>{
      const trigger=p.locator('[data-account-action="'+mode+'"]');
      await trigger.click();
      const submit=p.locator('#account-submit'),mail=p.locator('#account-email');
      await mail.fill('unit@example.invalid');
      await submit.click();
      assert.equal(await p.evaluate(()=>qa.account.length),0);
      await mail.fill('ui-test-000@dsns.gov.ua');
      await submit.click();
      await visible(p.locator('#account-code'));
      assert.equal(await p.locator('#account-organization').isVisible(),mode==='register');
      if(mode==='register')await p.locator('#account-organization').fill('Навчальна організація');
      await p.locator('#account-code').fill('000000');
      await p.locator('#account-password').fill('x'.repeat(16));
      await submit.click();
      await visible(p.locator('#login-username'));
      assert.equal(await p.locator('#login-username').inputValue(),'ui-test-000@dsns.gov.ua');
      assert.deepEqual(await p.evaluate(()=>qa.account.map(a=>a.action)),['request','confirm']);
      await trigger.click();
      await p.locator('#account-step').click();
      await visible(p.locator('#account-code'));
      await p.locator('#account-back').click();
      assert(await trigger.evaluate(el=>el===document.activeElement));
    });
  }
  await test('account.cancel-pending','?login&slow',async p=>{
    await p.locator('[data-account-action="register"]').click();
    await p.locator('#account-email').fill('ui-test-000@dsns.gov.ua');
    await p.locator('#account-submit').click();
    await p.locator('#account-back').click();
    await p.waitForFunction(()=>qa.account.length===1);
    await hidden(p.locator('#account-panel'));
    assert.equal(await p.locator('#login-username').inputValue(),'');
  });
  await test('feed.paging','#/',async p=>{
    const cards=p.locator('[data-argus-post-id]');
    await count(cards,50);
    await p.locator('.post-list__footer button').first().press('Enter');
    await count(cards,100);
    await p.locator('.post-list__footer button').first().press('Enter');
    await count(cards,150);
    const ids=await cards.evaluateAll(rows=>rows.map(row=>row.dataset.argusPostId));
    assert.equal(new Set(ids).size,150);
    assert.deepEqual(ids,Array.from({length:150},(_,i)=>'p'+i));
  });
  await test('feed.platforms','#/',async p=>{
    const pills=p.locator('.source-tabs button.source-tabs__pill');
    assert((await pills.count())>=10);
    for(let i=1;i<await pills.count();i++){
      await pills.nth(i).click();
      await visible(pills.nth(i).and(p.locator('.source-tabs__pill--active')));
      const labels=await p.locator('.post-card__platform-badge').allTextContents();
      assert.equal(new Set(labels).size,1);
    }
    await pills.first().click();
    await count(p.locator('[data-argus-post-id]'),50);
  });
  await test('feed.keyword','#/',async p=>{
    const selection=p.locator('.keyword-tools select');
    await p.locator('.feed-grid-choice').check();
    await selection.focus();
    await selection.selectOption('w1');
    assert(await selection.evaluate(node=>node===document.activeElement));
    assert(await p.locator('.feed-grid-choice').isChecked());
    const text=await p.locator('.post-card__text').allTextContents();
    assert(text.length>0 && text.every(row=>row.includes('Тренування')));
    await selection.selectOption('');
    await count(p.locator('[data-argus-post-id]'),50);
  });
  await test('feed.reader','#/',async p=>{
    const opener=p.locator('[data-argus-post-id="p0"] .post-reader-open');
    await opener.press('Enter');
    const detail=p.locator('dialog.post-reader[open]');
    assert.match(await detail.locator('.post-reader__text').textContent(),/Кінець документа\.$/);
    assert.equal(await detail.locator('a').getAttribute('rel'),'noopener noreferrer');
    await p.keyboard.press('Escape');
    await hidden(detail);
    assert(await opener.evaluate(el=>el===document.activeElement));
  });
  await test('feed.photo-retry','?error=media#/',async p=>{
    await p.locator('[data-argus-post-id="p0"] .post-reader-open').click();
    const photo=p.locator('.post-reader__load').first();
    await photo.click();
    await visible(photo.filter({hasText:'Повторити'}));
    await p.evaluate(()=>qa.failed=null);
    await photo.click();
    const image=p.locator('.post-reader__media img');
    await visible(image);
    await image.scrollIntoViewIfNeeded();
    await image.evaluate(img=>img.decode());
    assert.equal(await image.evaluate(img=>img.naturalWidth),16);
    await p.keyboard.press('Escape');
    assert.equal(await p.evaluate(()=>qa.released.length),1);
  });
  await test('feed.video','#/',async p=>{
    if(!await p.evaluate(()=>window.MediaRecorder?.isTypeSupported('video/mp4'))){
      const temp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'argus-ui-'));
      try {
        const file=path.join(temp,'clip.mp4');
        require('node:child_process').execFileSync('ffmpeg',[
          '-nostdin','-hide_banner','-loglevel','error','-f','lavfi','-i','color=blue:size=64x64:rate=4',
          '-t','0.5','-threads','1','-an','-c:v','libx264','-profile:v','baseline','-movflags','+faststart',file
        ],{timeout:10000});
        await p.evaluate(data=>qa.video=data,fs.readFileSync(file).toString('base64'));
      }catch(error){
        if(error.code==='ENOENT')return 'UNSUPPORTED';
        throw error;
      }finally{fs.rmSync(temp,{recursive:true,force:true});}
    }
    await p.locator('[data-argus-post-id="p0"] .post-reader-open').click();
    await p.locator('.post-reader__load').nth(1).click();
    await p.waitForFunction(()=>document.querySelector('.post-reader__media video')?.videoWidth===64);
    await p.keyboard.press('Escape');
    assert.equal(await p.evaluate(()=>qa.released.length),1);
  });
  await test('feed.offline','#/',async (p,c)=>{
    await c.setOffline(true);
    await visible(p.locator('.argus-net'));
    await visible(p.locator('.post-card').first());
    await c.setOffline(false);
    await hidden(p.locator('.argus-net'));
  });
  await test('dsns.reader','#/dsns',async p=>{
    const cards=p.locator('.dsns-res-card');
    await visible(cards.first());
    await cards.first().locator('.post-reader-open').click();
    await visible(p.locator('.post-reader__text'));
    await button(p.locator('dialog.post-reader'),'Назад').click();
    assert(p.url().endsWith('#/dsns'));
    await p.locator('.topbar__search-input').fill('Вітер');
    await p.waitForFunction(()=>document.querySelectorAll('.dsns-res-card').length<45);
    const all=await cards.allTextContents();
    assert(all.length && all.every(s=>s.includes('Вітер')));
  });
  await test('dsns.export','#/dsns',async p=>{
    const [download]=await Promise.all([p.waitForEvent('download'),button(p,'Експорт').click()]);
    const csv=fs.readFileSync(await download.path(),'utf8');
    assert(csv.includes('Синтетичний допис 48.'));
    assert(!csv.includes('Синтетичний допис 0.'));
  });
  await test('comments.filters','#/comments',async p=>{
    const rows=p.locator('.comment-row');
    await count(rows,5);
    for(const [topic,n] of [['staff',2],['2',1],['1',3],['',5]]){
      await p.locator('[data-topic="'+topic+'"]').click();
      await count(rows,n);
    }
    await byLabel(p,'Усі платформи').selectOption('threads');
    await count(rows,2);
    await byLabel(p,'Будь-яка тональність').selectOption('positive');
    await count(rows,1);
    await byLabel(p,'Усі джерела').selectOption('s2');
    await count(rows,0);
    await button(p,'Скинути фільтри').click();
    await count(rows,5);
    await byLabel(p,'Пошук у коментарях').fill('пояснення');
    await byLabel(p,'Пошук у коментарях').blur();
    await count(rows,1);
    await button(p,'Скинути фільтри').click();
    await byLabel(p,'Від дати').fill('2026-12-15');
    await count(rows,0);
    await button(p,'Скинути фільтри').click();
    await byLabel(p,'До дати').fill('2026-12-13');
    await count(rows,0);
  });
  await test('comments.discussion','#/comments',async p=>{
    const card=p.locator('[data-post-id="p1"]');
    await visible(card.locator('.comment-row--reply'));
    await card.locator('.comment-row--reply button').first().click();
    await card.locator('.post-reader-open').click();
    await visible(p.locator('.post-reader__text'));
    await p.keyboard.press('Escape');
    await button(card,'Відкрити все обговорення').click();
    await count(p.locator('.comment-row'),2);
    await button(p,'До всіх обговорень').click();
    await count(p.locator('.comment-row'),5);
  });
  for(const error of ['catalog','page']){
    await test('comments.retry-'+error,'?error='+error+'#/comments',async p=>{
      await visible(button(p,'Спробувати ще раз'));
      await p.evaluate(()=>qa.failed=null);
      await button(p,'Спробувати ще раз').click();
      await count(p.locator('.comment-row'),5);
    });
  }
  await test('comments.slow-unmount','?slow#/comments',async p=>{
    await visible(p.locator('.cloud-comments'));
    await p.locator('.sidebar__nav a[href="#/keywords"]').click();
    await visible(p.locator('.cloud-keywords'));
    await p.waitForTimeout(900); // slower than the synthetic catalog response
    await hidden(p.locator('.cloud-comments'));
    await visible(p.locator('.cloud-keywords'));
  });
  await test('sources.sort-page','#/sources',async p=>{
    const rows=p.locator('.data-table tbody tr');
    await count(rows,10);
    const sort=p.locator('.data-table__sort-btn');
    assert.equal(await sort.count(),3);
    for(let i=0;i<3;i++){
      await sort.nth(i).click();
      const before=await rows.allTextContents();
      await sort.nth(i).click();
      assert.notDeepEqual(await rows.allTextContents(),before);
    }
    await button(p.locator('.data-table-footer'),'2').click();
    assert.match(await p.locator('.data-table-footer__summary').textContent(),/11.+20/);
    await rows.first().locator('button').last().click();
    await visible(p.locator('.modal-card'));
    await p.keyboard.press('Escape');
    await hidden(p.locator('.modal-card'));
  });
  await test('sources.search','#/sources',async p=>{
    const search=p.locator('.search-input__field'),rows=p.locator('.data-table tbody tr');
    await search.fill('редакція 73');
    await count(rows,1);
    assert.match(await rows.first().textContent(),/редакція 73/);
    await search.fill('Немає такого');
    await count(rows,0);
    await search.fill('');
    await count(rows,10);
  });
  await test('sources.filters','#/sources',async p=>{
    await byLabel(p,'Тип джерела').selectOption('general');
    assert.match(await p.locator('.data-table-footer__summary').textContent(),/48$/);
    await byLabel(p,'Тип джерела').selectOption('all');
    await byLabel(p,'Платформа').selectOption('rss');
    await count(p.locator('.data-table tbody tr'),6);
    await byLabel(p,'Тип джерела').selectOption('dsns');
    await count(p.locator('.data-table tbody tr'),2);
    await byLabel(p,'Статус').selectOption('inactive');
    await count(p.locator('.data-table tbody tr'),1);
    await button(p,'Скинути фільтри').click();
    await count(p.locator('.data-table tbody tr'),10);
  });
  await test('sources.dialog','#/sources',async p=>{
    await button(p,'Додати джерело').click();
    const modal=p.locator('.modal-card');
    await button(modal,'Додати джерело').click();
    await visible(modal.locator('.inline-banner'));
    await button(modal,'ДСНС ресурси').click();
    await modal.locator('input').first().fill('Навчальний каталог');
    for(const address of ['ftp://example.invalid/','https://account@example.invalid/']){
      await modal.locator('input').last().fill(address);
      await button(modal,'Додати джерело').click();
      await visible(modal.locator('.inline-banner'));
      assert.equal(await p.evaluate(()=>Boolean(qa.added)),false);
    }
    await modal.locator('input').last().fill('https://example.invalid/training');
    await button(modal,'Додати джерело').click();
    await hidden(modal);
    assert.equal(await p.evaluate(()=>qa.added.origin),'dsns');
  });
  await test('keywords.crud','#/keywords',async p=>{
    const field=byLabel(p,'Слово або фраза'),list=p.locator('.cloud-keywords li');
    await count(list,2);
    await field.fill('  ТРЕНУВАННЯ ');
    await field.press('Enter');
    await count(list,2);
    await field.fill('Погода');
    await field.press('Enter');
    await count(list,3);
    const row=list.filter({hasText:'Погода'});
    await row.getByRole('button',{name:/Редагувати/}).click();
    await button(p,'Скасувати').click();
    assert.equal(await field.inputValue(),'');
    await row.getByRole('button',{name:/Редагувати/}).click();
    await field.fill('Стихія');
    await field.press('Enter');
    await list.filter({hasText:'Стихія'}).getByRole('button',{name:/Видалити/}).click();
    await count(list,2);
    await list.filter({hasText:'Тренування'}).locator('a').click();
    await visible(p.locator('.post-card').first());
    assert.equal(await p.locator('.keyword-tools select').inputValue(),'w1');
  });
  await test('keywords.failed-write','?error=write#/keywords',async p=>{
    const field=byLabel(p,'Слово або фраза');
    await field.fill('Навчання');
    await field.press('Enter');
    await count(p.locator('.cloud-keywords li'),2);
    assert.equal(await field.inputValue(),'Навчання');
    assert(await field.isEnabled());
    await p.evaluate(()=>qa.failed=null);
    await field.press('Enter');
    await count(p.locator('.cloud-keywords li'),3);
  });
  await test('maps.catalog','#/maps',async p=>{
    const choices=p.locator('.maps-item');
    assert((await choices.count())>=4);
    for(let i=0;i<await choices.count();i++){
      await choices.nth(i).click();
      assert.equal(await choices.nth(i).getAttribute('aria-pressed'),'true');
      assert.equal(await p.locator('.maps-selected').textContent(),await choices.nth(i).locator('strong').textContent());
      assert.match(await p.locator('.maps-original').getAttribute('href'),/^https:\/\//);
      const frame=p.locator('.maps-frame');
      if(await frame.count())assert.equal(await frame.getAttribute('referrerpolicy'),'no-referrer');
      else await visible(p.locator('.maps-fallback'));
    }
    await p.locator('.maps-collapse').click();
    await hidden(choices.first());
    await p.locator('.maps-collapse').click();
    await visible(choices.first());
  });
  await test('maps.theme-refresh','#/maps',async p=>{
    await p.locator('.maps-options summary').click();
    for(const mode of ['dark','light','system','dark']){
      await p.locator('.maps-theme [data-theme="'+mode+'"]').click();
      if(mode!=='system')assert.equal(await p.locator('.argus-maps').getAttribute('data-theme'),mode);
    }
    await button(p.locator('.maps-tools'),'Оновити').click();
    await reloaded(p);
    assert.equal(await p.locator('.argus-maps').getAttribute('data-theme'),'dark');
  });
  await test('maps.fullscreen','#/maps',async p=>{
    await p.locator('.maps-expand').click();
    await visible(p.locator('.maps-exit'));
    await p.locator('.maps-exit').click();
    await hidden(p.locator('.maps-exit'));
  });
  await test('tv.catalog','#/tv',async p=>{
    const channels=p.locator('.tv-channel:visible');
    await count(channels,3);
    await channels.first().locator('.tv-favorite').click();
    await button(p,'Обрані канали').click();
    await count(channels,1);
    await button(p,'Усі країни').click();
    await count(channels,3);
    await p.locator('.tv-search').fill('Європа');
    await count(channels,1);
    await p.locator('.tv-search').fill('Немає такого');
    await visible(p.locator('.tv-catalog .tv-empty'));
    await p.locator('.tv-search').fill('');
    await channels.nth(1).locator('.tv-channel-select').click();
    assert.match(await p.locator('.tv-tile-header').textContent(),/Тест 1/);
  });
  await test('tv.wall','#/tv',async p=>{
    const tiles=p.locator('.tv-tile');
    for(const n of [1,4,9,16,4]){
      await p.locator('.tv-layouts [data-layout="'+n+'"]').click();
      await count(tiles,n);
    }
    await tiles.first().locator('.tv-move').selectOption('2');
    assert.match(await tiles.nth(2).textContent(),/Тест 0/);
    await p.locator('.tv-presets summary').click();
    await byLabel(p,'Назва конфігурації').fill('Навчання');
    await button(p,'Зберегти стіну').click();
    await p.locator('.tv-layouts [data-layout="1"]').click();
    await byLabel(p,'Збережені стіни').selectOption('0');
    await count(tiles,4);
    await reloaded(p);
    await count(tiles,4);
    await p.locator('.tv-presets summary').click();
    await button(p,'У хмару').click();
    await p.locator('.tv-layouts [data-layout="1"]').click();
    await button(p,'Із хмари').click();
    await count(tiles,4);
  });
  await test('tv.controls','#/tv',async p=>{
    const tile=p.locator('.tv-tile').first();
    await tile.locator('[data-audio]').click();
    assert.equal(await p.evaluate(()=>qa.audio.muted),false);
    await button(p,'Вимкнути весь звук').click();
    assert.equal(await p.evaluate(()=>qa.audio.muted),true);
    await tile.locator('.tv-source').selectOption('backup');
    await button(tile,'Оновити').click();
    assert.deepEqual(await p.evaluate(()=>qa.player.slice(-2)),['backup','retry']);
  });
  for(const [tab,date,n] of [['feed','2026-12-14',23],['dsns','2026-12-13',21]]){
    await test(tab+'.period',tab==='feed'?'#/':'#/dsns',async p=>{
      const cards=p.locator(tab==='feed'?'.post-card':'.dsns-res-card');
      const original=await cards.count();
      assert(original>n);
      const period=p.locator('#feed-period'),popup=p.locator('.popover--calendar');
      await period.click();
      await button(popup,'Попередній місяць').click();
      await button(popup,'Наступний місяць').click();
      await button(popup,date).click();
      await button(popup,'Застосувати').click();
      await count(cards,n);
      await period.click();
      await button(popup,'Скинути').click();
      await count(cards,original);
    });
  }
  await test('dsns.platforms','#/dsns',async p=>{
    const pills=p.locator('.pill-filter');
    assert.equal(await pills.count(),9);
    for(let i=1;i<await pills.count();i++){
      await pills.nth(i).click();
      assert.equal(await pills.nth(i).getAttribute('aria-pressed'),'true');
      const labels=await p.locator('.dsns-feed-platform').allTextContents();
      assert.equal(new Set(labels).size,1);
    }
    await pills.first().click();
    const unit=byLabel(p,'Підрозділ');
    await unit.selectOption({index:1});
    await count(p.locator('.dsns-res-card'),0);
    await unit.selectOption('all');
    await count(p.locator('.dsns-res-card'),48);
  });
  await test('account.clear-fields','?login',async p=>{
    await p.locator('#login-password-input').fill('x'.repeat(16));
    await p.locator('[data-account-action=reset]').click();
    await p.locator('#account-step').click();
    await p.locator('#account-code').fill('000000');
    await p.locator('#account-password').fill('x'.repeat(16));
    await p.locator('#account-step').click();
    for(const id of ['login-password-input','account-password','account-code']){
      assert.equal(await p.locator('#'+id).inputValue(),'');
    }
    await p.keyboard.press('Escape');
    await hidden(p.locator('#account-panel'));
  });
  await test('feed.search','#/',async p=>{
    const query=p.locator('.topbar input').first();
    await query.fill('Синтетичний допис 73.');
    await count(p.locator('.post-card'),1);
    await visible(p.locator('[data-argus-post-id="p73"]'));
    await query.fill('');
    await count(p.locator('.post-card'),50);
  });
  await test('feed.clipboard','#/',async p=>{
    await p.evaluate(()=>Object.defineProperty(navigator,'clipboard',{configurable:true,
      value:{async writeText(value){if(qa.failed)throw new Error('Denied');qa.clipboard=value;}}}));
    await p.locator('[data-argus-post-id="p0"] .post-reader-open').click();
    await p.locator('.post-reader__copy-text').click();
    assert.equal(await p.evaluate(()=>qa.clipboard),await p.locator('.post-reader__text').textContent());
    await p.locator('.post-reader__copy-link').click();
    assert.equal(await p.evaluate(()=>qa.clipboard),'https://example.invalid/news/0');
    await p.evaluate(()=>qa.failed='clipboard');
    await p.locator('.post-reader__copy-text').click();
    assert.match(await p.locator('.post-reader__feedback').textContent(),/Не вдалося/);
  });
  await test('keywords.search','#/keywords',async p=>{
    const search=byLabel(p,'Пошук у списку');
    await search.fill('ВІТЕР');
    await count(p.locator('.cloud-keywords li'),1);
    await search.fill('Немає збігів');
    await count(p.locator('.cloud-keywords li'),0);
    await search.fill('');
    await count(p.locator('.cloud-keywords li'),2);
  });
  await test('fallback-ai.stream-filters','#/argus-ai',async p=>{
    await p.locator('.rag-search-options summary').click();
    await byLabel(p,'Від').fill('2026-12-10');
    await byLabel(p,'До').fill('2026-12-12');
    await byLabel(p,'Платформа').selectOption('rss');
    await byLabel(p,'Потік').selectOption('dsns');
    const field=p.locator('.rag-compose textarea');
    await field.fill('Тема');
    await field.press('Shift+Enter');
    await field.press('Enter');
    await visible(p.locator('.rag-assistant strong').filter({hasText:'Тестова відповідь'}));
    assert.deepEqual(await p.evaluate(()=>qa.chat.filters),{
      from:'2026-12-09T22:00:00.000Z',to:'2026-12-12T22:00:00.000Z',platforms:['rss'],origins:['dsns']
    });
    await p.locator('.rag-evidence summary').click();
    await button(p,'Відкрити в ARGUS').click();
    assert.match(await p.locator('.rag-dialog p').textContent(),/Працівник ДСНС/);
    await button(p.locator('.rag-dialog'),'Закрити').click();
    await hidden(p.locator('.rag-dialog'));
  });
  await test('fallback-ai.history','#/argus-ai',async p=>{
    await byLabel(p,'Історія діалогів').selectOption('c');
    await visible(p.getByText('Попередній запит',{exact:true}));
    await button(p,'Нова розмова').click();
    assert.equal(await p.locator('.rag-message').count(),0);
  });
  await test('fallback-ai.cancel','?slow#/argus-ai',async p=>{
    await p.locator('.rag-compose textarea').fill('Пауза');
    await button(p,'Надіслати').click();
    await button(p,'Зупинити').click();
    await hidden(button(p,'Зупинити'));
    assert(await button(p,'Надіслати').isEnabled());
    assert.match(await p.locator('.rag-transcript').textContent(),/зупинено/);
  });
  await test('fallback-ai.retry','?error=chat#/argus-ai',async p=>{
    await visible(button(p,'Перевірити підключення'));
    await p.evaluate(()=>qa.failed='rate');
    await button(p,'Перевірити підключення').click();
    await p.locator('.rag-compose textarea').fill('Тест');
    await button(p,'Надіслати').click();
    await visible(p.locator('.rag-transcript').getByText(/Ліміт/i));
  });
  await test('profile.rename','#/profile',async p=>{
    const field=byLabel(p,'Ім’я в ARGUS');
    await field.fill('Навчальний профіль');
    await button(p,'Зберегти').click();
    await reloaded(p);
    assert.equal(await field.inputValue(),'Навчальний профіль');
  });
  await test('profile.avatar','#/profile',async p=>{
    const field=p.locator('.control-center input[type=file]');
    await field.setInputFiles({name:'large.png',mimeType:'image/png',buffer:Buffer.alloc(9000)});
    assert.equal(await field.inputValue(),'');
    const image=await p.evaluate(()=>{
      const canvas=document.createElement('canvas');
      canvas.width=canvas.height=16;
      canvas.getContext('2d').fillRect(0,0,16,16);
      return canvas.toDataURL().split(',')[1];
    });
    await field.setInputFiles({name:'pixel.png',mimeType:'image/png',buffer:Buffer.from(image,'base64')});
    await visible(p.locator('.control-avatar'));
    await button(p,'Зберегти').click();
    await reloaded(p);
    assert.match(await p.locator('.control-avatar').getAttribute('src'),/^data:image\/png/);
    await button(p,'Прибрати власний аватар').click();
    await hidden(p.locator('.control-avatar'));
    await button(p,'Зберегти').click();
    await reloaded(p);
    assert.equal(await p.evaluate(()=>qa.saved.value.avatar),'');
  });
  await test('personalization.save-reset','#/personalization',async p=>{
    for(const [name,value] of [['Тема','dark'],['Розмір шрифту','18'],['Публікацій на сторінці','20'],
      ['Щільність стрічки','compact'],['Формат дати','iso'],['Стартова сторінка','/comments']]){
      await byLabel(p,name).selectOption(value);
    }
    await byLabel(p,'Зображення').uncheck();
    await byLabel(p,'Відео').uncheck();
    await byLabel(p,'Акцентний колір').fill('#7144aa');
    await p.locator('.control-tab-order summary').click();
    await p.locator('.control-order').first().locator('button').last().click();
    await button(p,'Зберегти').click();
    await reloaded(p);
    assert.equal(await byLabel(p,'Тема').inputValue(),'dark');
    assert.equal(await byLabel(p,'Відео').isChecked(),false);
    assert.equal(await p.evaluate(()=>qa.saved.value.tabOrder[0]),'/dsns');
    assert.equal(await p.evaluate(()=>document.documentElement.dataset.density),'compact');
    assert.equal(await p.evaluate(()=>qa.saved.value.accent),'#7144aa');
    await button(p,'Відновити стандартні параметри').click();
    assert.equal(await byLabel(p,'Тема').inputValue(),'system');
  });
  await test('personalization.error','#/personalization',async p=>{
    await byLabel(p,'Часова зона IANA').fill('Invalid/Zone');
    await button(p,'Зберегти').click();
    assert.equal(await byLabel(p,'Часова зона IANA').getAttribute('aria-invalid'),'true');
    assert.equal(await p.evaluate(()=>qa.saved.version),null);
    await byLabel(p,'Часова зона IANA').fill('Europe/Kyiv');
    await p.evaluate(()=>qa.failed='save');
    await button(p,'Зберегти').click();
    await visible(p.locator('.control-status[role=alert]'));
    assert.equal(await p.evaluate(()=>qa.saved.version),null);
    await p.evaluate(()=>qa.failed=null);
    await button(p,'Зберегти').click();
    assert.equal(await p.evaluate(()=>qa.saved.version),'1');
  });
  await test('notifications.save','#/notifications',async p=>{
    await byLabel(p,'Нові публікації').check();
    await byLabel(p,'Ключові слова через кому').fill(' вітер, буря ');
    await byLabel(p,'Мінімальний інтервал').selectOption('300');
    await byLabel(p,'Пріоритет').selectOption('critical');
    await button(p,'Зберегти').click();
    await reloaded(p);
    const n=await p.evaluate(()=>qa.saved.value.notifications);
    assert(n.enabled && n.frequency===300 && n.priority==='critical');
    assert.deepEqual(n.keywords,['вітер','буря']);
  });
  await test('notifications.permission','#/notifications',async p=>{
    await byLabel(p,'Сповіщення браузера').check();
    await button(p,'Зберегти').click();
    await visible(p.locator('.control-status[role=alert]'));
    assert.equal(await p.evaluate(()=>qa.saved.version),null);
  });
  await test('settings.sections','#/settings',async p=>{
    for(const section of ['profile','notifications','system','general']){
      const item=p.locator('.control-settings-nav [data-section="'+section+'"]');
      await item.click();
      assert.equal(await item.getAttribute('aria-pressed'),'true');
      assert.equal(await p.locator('#control-settings-section-title').textContent(),await item.textContent());
    }
  });
  await test('help.search','#/help',async p=>{
    const search=p.locator('.control-center input[type=search]');
    await search.fill('401');
    await count(p.locator('.control-center details'),1);
    await p.locator('.control-center details summary').click();
    await visible(p.locator('.control-center details[open]'));
    await search.fill('zxzxz');
    await count(p.locator('.control-center details'),0);
    await button(p,'Очистити').click();
    assert(await p.locator('.control-center details').count()>1);
    assert(await search.evaluate(el=>el===document.activeElement));
  });
  await test('navigation.filters','#/filters',async p=>{
    const menu=p.locator('nav[aria-label="Розділи з фільтрами"]');
    for(const [href,selector] of [['#/','.post-card'],['#/dsns','.dsns-res-card'],['#/comments','.comment-row'],['#/keywords','.cloud-keywords']]){
      await menu.locator('a[href="'+href+'"]').click();
      await visible(p.locator(selector).first());
      await p.goBack();
      await visible(menu);
    }
  });
  await test('navigation.user','#/',async p=>{
    const user=p.locator('.sidebar__user-button');
    for(const [name,slug] of [['Персоналізація','personalization'],['Профіль','profile'],['Налаштування','settings'],['Довідка','help']]){
      await user.click();
      await button(p.locator('.sidebar__user-panel'),name).click();
      assert(p.url().endsWith('#/'+slug));
      await visible(p.getByRole('heading',{name,exact:true}));
    }
    await p.goBack();
    assert(p.url().endsWith('#/settings'));
    await p.goForward();
    assert(p.url().endsWith('#/help'));
  });
  await test('navigation.logout','#/',async p=>{
    const open=async()=>{
      await p.locator('.sidebar__user-button').click();
      await button(p.locator('.sidebar__user-panel'),'Вийти').click();
    };
    await open();
    await button(p.locator('.modal-card'),'Скасувати').click();
    assert(await p.evaluate(()=>ArgusCloud.authenticated));
    if(!await p.locator('.sidebar__user-panel').isVisible())await open();
    else await button(p.locator('.sidebar__user-panel'),'Вийти').click();
    await button(p.locator('.modal-card'),'Вийти').click();
    await visible(p.locator('#cloud-login'));
    assert.equal(await p.evaluate(()=>ArgusCloud.authenticated),false);
  });
}
(async()=>{
  const executablePath=browserName==='chromium'?process.env.CHROME_PATH:undefined;
  const browser=await playwright[browserName].launch({headless:true,executablePath});
  try{await suite(browser);}
  finally{await browser.close();}
  const failed=results.filter(r=>r.status==='FAIL');
  const passed=results.filter(r=>r.status==='PASS');
  console.log(JSON.stringify({browser:browserName,passed:passed.length,failed:failed.length,results},null,2));
  if(failed.length)process.exitCode=1;
})().catch(error=>{console.error(error);process.exitCode=1;});
