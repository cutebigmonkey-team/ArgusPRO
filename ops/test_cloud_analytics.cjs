// Isolated browser QA; all network requests outside this test origin are blocked.
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH});
 try {
  const context=await browser.newContext({viewport:{width:1440,height:1100}});
  let external=0;const errors=[];
  await context.route('**/*',route=>{
   const u=new URL(route.request().url());if(u.hostname!=='argus-test.invalid'){external++;return route.abort();}
   if(u.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/styles.css"><div id="app-root"></div><script src="/app.js"></script>'});
   const rel=u.pathname.slice(1),folder=rel.endsWith('.mjs')?'frontend/cloud':'frontend/web';
   const file=path.resolve(root,folder,rel);
   if(!file.startsWith(path.join(root,folder)+path.sep)||!fs.existsSync(file))return route.fulfill({status:404});
   return route.fulfill({path:file,contentType:rel.endsWith('.mjs')?'text/javascript':rel.endsWith('.wasm')?'application/wasm':rel.endsWith('.js')?'text/javascript':rel.endsWith('.css')?'text/css':'image/svg+xml'});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
  await page.goto('https://argus-test.invalid/#/analytics');
  await page.evaluate(async()=>{
   const {createWorkspaceData}=await import('/workspace-data.mjs');
   const now=new Date(Date.now()-60000).toISOString();
   window.readyTestItems=[{id:'isolated:1',platform:'rss',origin:'general',source_id:'source',text:'ІЗОЛЬОВАНИЙ ТЕСТ пожежа',published_at:now,files:[],engagement:{views:120,likes:0,comments:2,shares:1}},
    {id:'isolated:2',platform:'telegram',origin:'dsns',source_id:'official',source_name:'Ізольоване офіційне джерело',text:'ІЗОЛЬОВАНИЙ ТЕСТ ДСНС',published_at:now,files:[],engagement:{views:50,comments:0,shares:3}}];
   window.testItems=[];window.testArchivePhase='loading';
   window.testAnalysis=null;
   window.rebuild=()=>{window.testResponse=createWorkspaceData({items:testItems},testAnalysis,[{id:'source',platform:'rss',category:'media',name:'Ізольоване джерело'}]);};
   const {syncAnalyticsLoad}=await import('/analytics-preview.mjs');
   const preview=createWorkspaceData({items:readyTestItems});
   window.testSync=()=>syncAnalyticsLoad(document.getElementById('app-root'),false,
     {started:Date.now(),verified:43,total:120,pages:1},preview,()=>{});
   window.testViewReady=false;
   rebuild();window.ArgusCloud={authenticated:true,response:path=>testArchivePhase==='loading'&&!testViewReady&&path.startsWith('/api/analytics/summary')
     ? JSON.stringify({status:503,body:{error:'pending'}}) : testResponse(path),
    archiveSnapshot:()=>({phase:testArchivePhase,...(testViewReady?{analyticsReady:true}:{}),snapshot:{items:testItems},error:''}),
    control:{translate:text=>text,preferences:()=>({pageSize:50,language:'uk'}),
     formatDate:iso=>new Date(iso).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'})},
    keywords:{selectedWord:()=>'',list:()=>[],mountSelect:()=>{}}};
   await ArgusModule();
  });
  assert((await page.locator('body').innerText()).includes('Завантаження аналітики...'));
  assert.equal(await page.locator('.kpi-card__value').count(),0);
  for(const [name,views] of [['Всі пости','120'],['ДСНС','50'],['Всі пости','120']]){
   await page.getByRole('main').getByRole('button',{name,exact:true}).click();
   await page.evaluate(()=>{testSync();testSync();});
   const preview=page.locator('.analytics-sync');
   assert.equal(await preview.count(),1);
   assert((await preview.innerText()).includes('Попередні показники'));
   assert((await preview.innerText()).includes('Перевірено змін: 43 / 120'));
   assert.deepEqual((await preview.locator('.kpi-card__value').allTextContents()).slice(0,3),['1','1',views]);
  }
  // The analytics projection can be ready while other tabs still need the archive.
  await page.evaluate(()=>{
   testItems=readyTestItems;testViewReady=true;rebuild();
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  for(const [name,index,views] of [['Всі пости',2,'120'],['ДСНС',1,'50'],['Всі пости',2,'120']]){
   await page.getByRole('main').getByRole('button',{name,exact:true}).click();
   assert(!(await page.locator('body').innerText()).includes('Завантаження аналітики...'));
   assert.equal(await page.locator('.kpi-card__value').nth(index).innerText(),views);
   assert.equal(await page.evaluate(()=>ArgusCloud.archiveSnapshot().phase),'loading');
  }
  const card=title=>page.locator('.analytics-card').filter({has:page.getByText(title,{exact:true})});
  const toneTrend=card('Тональність постів у динаміці'),toneTotal=card('Тональність (загальна)');
  const dsnsTrend=card('Ставлення до ДСНС у динаміці'),dsnsTotal=card('Ставлення до ДСНС (TypeSafe)');
  await page.evaluate(()=>{
   window.toneSamples=['Дуже дякую за чудову роботу! Ви найкращі!',
    'Верховна Рада України ухвалила закон про внесення змін до бюджету.',
    'Це ганьба і повний жах! Огидно!',''];
   testItems=[{...readyTestItems[0],text:toneSamples[0]},readyTestItems[1]];
   rebuild();
   const prior=testResponse;
   testResponse=path=>{
    const data=JSON.parse(prior(path));
    if(path.startsWith('/api/analytics/summary')){
     data.body.overview=true;
     delete data.body.postToneByDay;
    }
    return JSON.stringify(data);
   };
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert.equal(await page.locator('.kpi-card__value').nth(2).innerText(),'120');
  assert.equal(await page.getByRole('button',{name:'Весь час',exact:true}).count(),0);
  assert((await toneTrend.innerText()).includes('Завантажуємо тональність за днями'));
  assert.equal(await toneTrend.locator('.area-chart__svg').count(),0);
  assert.deepEqual(await toneTotal.locator('.analytics-donut-row__value').allTextContents(),['(1)','(0)','(0)']);
  // A single publication day, 103 model ratings and no applicable TypeSafe ratings.
  await page.evaluate(()=>{
   testItems=Array.from({length:272},(_,i)=>({...readyTestItems[0],id:'tone:'+i,
    text:toneSamples[i<6?0:i<69?1:i<103?2:3]}));
   testAnalysis={assessments:Object.fromEntries(testItems.slice(0,22).map(({id})=>[id,{
    status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value:'not_applicable'}}
   }]))};
   rebuild();document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert((await toneTotal.innerText()).includes('Визначено для 103 із 272'));
  assert((await toneTotal.innerText()).includes('Без тексту — 169'));
  assert(!(await toneTotal.innerText()).includes('Попередніх оцінок'));
  assert((await page.locator('body').innerText()).includes('не застосовується до ДСНС — 22'));
  assert.equal(await dsnsTotal.count(),0);
  assert.equal(await dsnsTrend.count(),0);
  assert(await toneTotal.locator('.donut-chart__svg svg').isVisible());
  assert.deepEqual(await toneTotal.locator('.analytics-donut-row__value').allTextContents(),['(6)','(63)','(34)']);
  assert.deepEqual(await toneTotal.locator('.analytics-donut-row__pct').allTextContents(),['5.8%','61.2%','33.0%']);
  assert.equal(await toneTrend.locator('.area-chart__svg circle:not(.area-chart__dot)').count(),3);
  await toneTrend.locator('.area-chart__capture').hover();
  assert.deepEqual(await toneTrend.locator('.area-chart__tooltip-value').allTextContents(),['6','63','34']);
  await page.evaluate(()=>{
   testViewReady=false;testItems=readyTestItems;testAnalysis=null;testArchivePhase='ready';rebuild();
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert(!(await page.locator('body').innerText()).includes('Завантаження аналітики...'));
  assert.equal(await page.locator('.analytics-sync').count(),0);
  assert((await page.locator('body').innerText()).includes('Всього постів'));
  assert.equal(await page.locator('.kpi-card__value').first().innerText(),'1');
  assert(!(await page.locator('body').innerText()).includes('Індекс оцінок тимчасово недоступний'));
  const allText=await page.locator('body').innerText();assert(!allText.includes('Серед цих постів поки немає згадок'));
  await page.getByRole('button',{name:'Весь час',exact:true}).click();
  await page.getByText('24 години',{exact:true}).click();
  assert.equal(await page.getByRole('textbox',{name:'Ключове слово або фраза'}).count(),0);
  await page.evaluate(()=>{
   testItems.push({...testItems[0],id:'isolated:new',text:'Test'});rebuild();
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert(await page.getByRole('button',{name:'24 години',exact:true}).isVisible());
  assert.equal(await page.locator('.kpi-card__value').first().innerText(),'2');
  const estimated=await toneTotal.innerText();
  assert(estimated.includes('Визначено для 2 із 2'));
  assert(estimated.includes('Попередніх оцінок — 2'));
  assert(!estimated.includes('Без тексту'));
  assert.deepEqual(await toneTotal.locator('.analytics-donut-row__value').allTextContents(),['(0)','(1)','(1)']);
  assert(await toneTrend.locator('.area-chart__svg svg').isVisible());
  assert.equal(await dsnsTotal.count(),0);
  await page.evaluate(()=>{
   testItems=testItems.map(row=>row.origin==='dsns'?row:{...row,text:row.id==='isolated:new'?'https://example.org/item':''});
   const completed=()=>({status:'completed',version:'argus-dsns-v1',assessments:{
    sentiment:{value:'not_applicable'},topic:{value:'fire'}}});
   testAnalysis={assessments:{'isolated:1':completed(),'isolated:2':completed()}};
   rebuild();document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  const allAssessedText=await page.locator('body').innerText();
  assert(allAssessedText.includes('Оцінено дописів — 1. Тональність визначено для 0 із 2. Без визначеної тональності — 2 (не оцінено — 1, невизначено — 0, не застосовується до ДСНС — 1).'));
  assert((await toneTotal.innerText()).includes('Немає оцінок загального тону'));
  assert((await toneTotal.innerText()).includes('Без тексту — 2'));
  assert(!allAssessedText.includes('Немає перевірених оцінок тональності'));
  assert(allAssessedText.includes('Пожежі: + 0 / нейтральні 0 / − 0 / не застосовується до ДСНС 1'));
  assert(allAssessedText.includes('Загальний тон текстів (оцінка моделі)'));
  assert(allAssessedText.includes('Ставлення до ДСНС за TypeSafe'));
  assert.equal(await toneTotal.locator('.analytics-donut-row').count(),0);
  await page.evaluate(()=>{
   const extra=['negative','neutral','negative',null].map((value,i)=>{
    const id='isolated:mixed-'+i;
    testAnalysis.assessments[id]={status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value}}};
    const row={...testItems[0],id,text:toneSamples[i]};
    if(i===2)delete row.origin;
    return row;
   });
   testItems=testItems.concat(extra);
   rebuild();document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert.equal(await page.locator('.kpi-card__value').first().innerText(),'6');
  assert((await page.locator('body').innerText()).includes('Оцінено дописів — 5. Тональність визначено для 3 із 6. Без визначеної тональності — 3 (не оцінено — 1, невизначено — 1, не застосовується до ДСНС — 1).'));
  assert((await toneTotal.innerText()).includes('Позитивних — 1, нейтральних — 1, негативних — 1'));
  assert((await toneTotal.innerText()).includes('Без тексту — 3'));
  assert.deepEqual(await toneTotal.locator('.analytics-donut-row__value').allTextContents(),['(1)','(1)','(1)']);
  assert.deepEqual(await dsnsTotal.locator('.analytics-donut-row__value').allTextContents(),['(0)','(1)','(2)']);
  assert.equal(await dsnsTrend.locator('.area-chart__svg path').count(),2);
  await page.evaluate(()=>{
   testItems=readyTestItems.map(row=>row.origin==='dsns'?{...row,text:toneSamples[2]}:row);
   rebuild();document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  await page.getByRole('button',{name:'ДСНС',exact:true}).click();
  for(const name of ['Тональність','Тематики','Джерела','Пости','Огляд']){
   await page.getByRole('main').getByRole('button',{name,exact:true}).click();
   const body=await page.locator('body').innerText();
   assert(!body.includes('Завантаження аналітики'));
   if(['Тональність','Тематики'].includes(name)){
    assert(body.includes('Оцінено дописів — 1. Тональність визначено для 0 із 1. Без визначеної тональності — 1 (не оцінено — 0, невизначено — 0, не застосовується до ДСНС — 1).'));
    assert(!body.includes('Немає перевірених оцінок тональності'));
   }
   if(name==='Тональність'){
    assert.deepEqual(await toneTotal.locator('.analytics-donut-row__value').allTextContents(),['(0)','(0)','(1)']);
    assert.equal(await toneTrend.locator('.area-chart__svg path').count(),1);
    assert.equal(await dsnsTotal.count(),0);
   }
   if(name==='Тематики')assert(body.includes('Пожежі: + 0 / нейтральні 0 / − 0 / не застосовується до ДСНС 1'));
   if(name==='Пости')assert(body.includes('Немає даних про взаємодії'));
   if(name==='Джерела')assert(body.includes('Ізольоване офіційне джерело'));
  }
  await page.getByRole('main').getByRole('button',{name:'Тематики',exact:true}).click();
  await page.evaluate(()=>{
   testAnalysis.assessments['isolated:2'].assessments.sentiment.value=null;
   rebuild();document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  const uncertainText=await page.locator('body').innerText();
  assert(uncertainText.includes('Оцінено дописів — 1. Тональність визначено для 0 із 1. Без визначеної тональності — 1 (не оцінено — 0, невизначено — 1, не застосовується до ДСНС — 0).'));
  assert(uncertainText.includes('Пожежі: + 0 / нейтральні 0 / − 0 / невизначено 1'));
  await page.screenshot({path:path.join(root,'../ARGUS-analytics-isolated.png'),fullPage:true});
  // The late revision introduces a category, two official platforms and
  // a high-engagement post beyond the former row cap. No list fetch needed.
  await page.evaluate(()=>{
   const original=ArgusCloud.response;
   window.rankingReads=[];
   ArgusCloud.response=path=>{
    if(path.startsWith('/api/posts?'))rankingReads.push(path);
    return original(path);
   };
   testItems=readyTestItems.concat(Array.from({length:1001},(_,i)=>({
    ...readyTestItems[1],id:'rank:'+i,category:'regional',source_id:'unit',source_name:'Підрозділ VK',
    platform:'vk',text:'Публікація '+i,engagement:{views:3000000,likes:i,comments:1}
   })),{...readyTestItems[1],id:'ok:1',platform:'ok',source_id:'ok-unit',source_name:'Підрозділ ОК',
     engagement:{views:1,likes:8000}});
   rebuild();
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert.equal(await page.locator('.kpi-card__value').nth(1).innerText(),'3 003 000 051');
  await page.getByRole('main').getByRole('button',{name:'Джерела',exact:true}).click();
  assert.equal(await page.locator('.analytics-source-row__count').first().innerText(),'1001');
  assert((await page.locator('.analytics-source-row__name').allTextContents()).includes('Підрозділ ОК'));
  await page.getByRole('main').getByRole('button',{name:'Пости',exact:true}).click();
  assert.equal(await page.locator('.analytics-top-post').count(),5);
  assert.equal(await page.locator('.analytics-top-post__title').first().innerText(),'Публікація 1000');
  await page.getByRole('button',{name:'Усі категорії джерел',exact:true}).click();
  await page.getByText('regional',{exact:true}).click();
  assert.equal(await page.locator('.kpi-card__value').first().innerText(),'1 001');
  assert.deepEqual(await page.evaluate(()=>rankingReads),[]);
  await page.evaluate(()=>{testItems=readyTestItems;rebuild();});
  await page.getByRole('link',{name:'Всі пости',exact:true}).click();
  await page.locator('.post-card__stat').first().waitFor();
  assert.equal(await page.locator('.post-card__stat[title="Реакції: 0"]').count(),2);
  assert.equal(await page.locator('.post-card__stat[title="Перегляди: 120"]').count(),2);
  await page.getByRole('link',{name:'ДСНС ресурси',exact:true}).click();
  await page.locator('.dsns-res-card__stats-left').first().waitFor();
  assert.equal(await page.locator('.dsns-res-card__stats-left [title="Поширення: 3"]').count(),1);
  assert.equal(await page.locator('.dsns-res-card__stats-left [title="Перегляди: 50"]').count(),1);
  assert.equal(await page.locator('.dsns-res-card__stats-left [title="Реакції: джерело не надало лічильник"]').innerText(),'—');
  await page.getByRole('link',{name:'Аналітика',exact:true}).click();
  await page.locator('.kpi-card__value').first().waitFor();
  await page.evaluate(()=>{
   testResponse=()=>JSON.stringify({status:503,body:{error:'isolated outage'}});
   document.querySelector('[data-argus-on-argus-live-analytics]').dispatchEvent(new Event('argus-live-analytics'));
  });
  assert((await page.locator('body').innerText()).includes('Не вдалося завантажити аналітику'));
  assert.equal(await page.locator('.kpi-card__value').count(),0);
  await page.evaluate(async()=>{
   const {syncAnalyticsLoad}=await import('/analytics-preview.mjs');
   syncAnalyticsLoad(document.getElementById('app-root'),false,null,null,()=>{window.retried=true;});
  });
  await page.getByRole('button',{name:'Спробувати ще',exact:true}).click();
  assert.equal(await page.evaluate(()=>window.retried),true);
  assert.deepEqual(errors,[]);assert.equal(external,0);
  console.log('PASS: built WASM, pending archive to ready Analytics, both-origin assessment coverage, not-applicable and uncertain topics, every analytics section, live insertion, unknown metrics; zero external requests');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
