// Browser integration test. Install playwright in the test environment; no live data.
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const templates=Object.fromEntries(['daily','zvit'].map(n=>[n,fs.readFileSync(path.join(root,'frontend/web/report-templates',n+'.html'),'utf8')]));
const csp=fs.readFileSync(path.join(root,'frontend/cloud/workspace.html'),'utf8').match(/<meta http-equiv="Content-Security-Policy"[^>]+>/i)[0];
const post={id:'test:1',platform:'rss',source_name:'Тестове джерело',origin:'dsns',url:'https://example.org/source',text:'SYNTHETIC <img src=x onerror=alert(1)> publication',published_at:'2026-10-30T10:00:00Z',files:[]};
const report={filters:{period:'7d',platform:'all',region:'all',dsns:false,start:1792756800,end:1793361600},
  statistics:{posts:1,assessed:1,sources:1,positive:0,neutral:0,negative:1,sentiment_classified:1,positive_neutral_percent:0,negative_percent:100,critical:1,complaints:1,resonance:0,engagement:null},
  evidence:{positive:[],negative:['test:1'],critical:['test:1'],complaints:['test:1'],resonance:[],innovation:[],partners:[]},
  topics:[{topic:'fire',count:1,post_id:'test:1'}],platforms:[{platform:'rss',posts:1}],generated_at:'2026-10-30T12:00:00Z',status:'draft',note:'Synthetic test only'};
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
  try {
    const context=await browser.newContext({viewport:{width:Number(process.env.REPORT_VIEWPORT||1440),height:1000},acceptDownloads:true});
    let external=0;const errors=[];
    await context.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='argus-test.invalid'){external++;return route.abort();}
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="utf-8">'+csp+'<link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/workspace.css"><main id="main"></main>'});
      const relative=url.pathname.slice(1),folder=relative.startsWith('report-templates/')||relative==='styles.css'?'frontend/web':'frontend/cloud';
      const file=path.resolve(root,folder,relative);
      if(!file.startsWith(path.join(root,folder)+path.sep)||!fs.existsSync(file))return route.fulfill({status:404});
      return route.fulfill({path:file,contentType:file.endsWith('.mjs')?'text/javascript':file.endsWith('.svg')?'image/svg+xml':file.endsWith('.css')?'text/css':'text/html'});
    });
    const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
    await page.goto('https://argus-test.invalid/');
    const results=await page.evaluate(async({templates,post,report})=>{
      const m=await import('/reports.mjs');
      const result=[];
      for(const template of ['daily','zvit']) {
        const source=new DOMParser().parseFromString(templates[template],'text/html');
        const headings=[...source.querySelectorAll(template==='daily'?'.doc-title,.sec-title,.card-lbl,.top5-label':' .ph-title,.sec,.m-lbl')].map(e=>e.textContent);
        const structure=[...source.body.querySelectorAll('*')].map(e=>e.tagName+':'+e.className);
        const styles=source.querySelector('style').textContent;
        m.fillReport(source,template,report,{items:[post]});
        result.push({template,headingsSame:JSON.stringify(headings)===JSON.stringify([...source.querySelectorAll(template==='daily'?'.doc-title,.sec-title,.card-lbl,.top5-label':'.ph-title,.sec,.m-lbl')].map(e=>e.textContent)),
          structureSame:JSON.stringify(structure)===JSON.stringify([...source.body.querySelectorAll('*')].map(e=>e.tagName+':'+e.className)),stylesSame:styles===source.querySelector('style').textContent,
          fakeNames:source.body.textContent.includes('Хорунжий Олександр'),fakeNumbers:source.body.textContent.includes('47 вибухонебезпечних'),
          fakeSentiment:source.querySelector('.sent-pos')?.style.width,unknown:!!source.querySelector('[data-review="true"]'),
          injectedImages:source.querySelectorAll('img[src="x"]').length});
      }
      const latest={items:[{...post,published_at:new Date(Date.now()-60000).toISOString()}],snapshot_sha256:'b'.repeat(64)};
      const platforms=['telegram','facebook','instagram','threads','x','tiktok','vk','ok','youtube','mailru','max','website'];
      for(const platform of platforms){
        latest.items.push({...post,id:'mixed:'+platform,platform,origin:'general',text:platform==='tiktok'?'ДСНС отримала гуманітарну допомогу.\nДонор: Фонд з TikTok':'Огляд дня',
          views:24,published_at:latest.items[0].published_at});
        const entry=latest.items.at(-1);
        if(platform==='vk')Object.assign(entry,{source_name:'МЧС России',text:'Опубликована сводка о паводке в России.'});
        if(platform==='facebook')Object.assign(entry,{origin:'dsns',text:'ДСНС: спростовуємо фейк. Його поширили російські медіа.'});
        if(platform==='website')entry.text='Командувач НГУ Іван Коваль повідомив про участь у навчаннях.';
      }
      window.reportReads=0;
      const analysis={updated_at:new Date().toISOString(),assessments:{[post.id]:{version:'argus-dsns-v1',
        status:'completed',assessments:{sentiment:{value:'negative'},topic:{value:'innovation'},relevance:{value:true},
          complaint:{value:true},critical:{value:false}}}}};
      window.reports=m.createReportsController(async()=>{window.reportReads++;await new Promise((resolve,reject)=>{window.finishReportRead=resolve;window.failReportRead=()=>reject(new Error("Drive timeout"));});return {snapshot:latest,analysis};});
      reports.update({items:[]},null);
      reports.mount(document.getElementById('main'));
      return result;
    },{templates,post,report});
    for(const r of results){assert(r.headingsSame,r.template+' headings');assert(r.structureSame,r.template+' structure');assert(r.stylesSame,r.template+' CSS');assert(!r.fakeNames);assert(!r.fakeNumbers);assert(r.unknown);assert.equal(r.injectedImages,0);if(r.template==='daily')assert.equal(r.fakeSentiment,'0%');}
    const toneCases=await page.evaluate(async({templates,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const render=values=>{
        const items=[...values.map((value,i)=>({...post,id:'tone:'+i})),{...post,id:'unassessed'}];
        const analysis={assessments:Object.fromEntries(values.map((value,i)=>['tone:'+i,{
          status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value},critical:{value:i===0},
            complaint:{value:false},resonance:{value:false}}}]))};
        const snapshot={items,partial:true};
        const report=archiveReport(snapshot,analysis,{period:'all',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
        const daily=new DOMParser().parseFromString(templates.daily,'text/html');
        const weekly=new DOMParser().parseFromString(templates.zvit,'text/html');
        fillReport(daily,'daily',report,snapshot,analysis);fillReport(weekly,'zvit',report,snapshot,analysis);
        return {criticism:weekly.querySelectorAll('.m-val')[4].textContent,
          header:daily.querySelector('.doc-date').textContent,footnote:weekly.querySelector('.fn').textContent,
          narratives:weekly.querySelector('table.nt tbody').textContent,
          tone:[...daily.querySelectorAll('.sent-lbl')].map(el=>el.textContent),
          coverage:daily.querySelector('.pn-priority').textContent,totals:daily.querySelector('.pn-empty').textContent,
          neutral:report.statistics.neutral,critical:report.statistics.critical};
      };
      return {single:render(['neutral','not_applicable']),notApplicable:render(['not_applicable','not_applicable','not_applicable']),
        uncertain:render(['not_applicable',null]),negative:render(['negative','not_applicable']),none:render([])};
    },{templates,post});
    assert.equal(toneCases.notApplicable.criticism,'0 (оцінено 3 із 4)');
    assert.equal(toneCases.notApplicable.critical,1);assert.equal(toneCases.notApplicable.neutral,0);
    assert(toneCases.notApplicable.tone.every(label=>label.includes('не застосовується до ДСНС: 3; невизначено: 0; не оцінено: 1')));
    assert.equal(toneCases.uncertain.criticism,'0 (оцінено 1 із 3)');
    assert(toneCases.uncertain.tone.every(label=>label.includes('не застосовується до ДСНС: 1; невизначено: 1; не оцінено: 1')));
    assert.equal(toneCases.negative.criticism,'1 (оцінено 2 із 3)');
    assert.equal(toneCases.none.criticism,'Без оцінки');assert(toneCases.none.tone.every(label=>label.includes('без оцінок')));
    assert.match(toneCases.single.coverage,/Тональність визначено для 1 із 3 публікацій у вибірці/);
    assert.match(toneCases.single.totals,/нейтральних — 1, негативних — 0/);
    for(const label of [toneCases.single.header,toneCases.single.footnote])
      assert.match(label,/«Всі пости» — 0 · «ДСНС ресурси» — 3 · Тональність щодо ДСНС визначено для 1 із 3\./);
    for(const label of [toneCases.single.header,toneCases.single.footnote]){
      assert.match(label,/Усього публікацій — 3/);
      assert.match(label,/Загальний тон текстів \(оцінка моделі\)/);
      assert.match(label,/Без визначеної тональності — 2/);
    }
    assert.match(toneCases.single.footnote,/Позитивних — 0, нейтральних — 1, негативних — 0/);
    assert.doesNotMatch(toneCases.single.narratives,/Серед 1 публікацій/);
    const partnerFields=await page.evaluate(async({templates,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const daily=new DOMParser().parseFromString(templates.daily,'text/html');
      const snapshot={items:[{...post,text:'Рятувальники Кам’янця отримали новий генератор від італійських партнерів'}]};
      const report=archiveReport(snapshot,null,{period:'all',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      fillReport(daily,'daily',report,snapshot,null);
      const field=selector=>daily.querySelector(selector).textContent.trim();
      return [field('.partner-sum-donor'),field('.partner-sum-what'),field('.partner-donor-name'),
        ...[...daily.querySelectorAll('.partner-card .partner-row-val')].slice(0,2).map(el=>el.textContent.trim())];
    },{templates,post});
    assert.deepEqual(partnerFields,['італійських партнерів','новий генератор','італійських партнерів','новий генератор','Рятувальники Кам’янця']);
    const speakersCheck=await page.evaluate(async({templates,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const now=new Date('2026-10-30T12:00:00Z');
      return ['Т.в.о.','В.о.'].map(prefix=>{
        const snapshot={items:[
          {...post,id:'quote',title:'❗️',text:'❗️\n🔵 Рятувальники провели навчання. Голова ДСНС України Іван Коваль: «Усі учасники впоралися».'},
          {...post,id:'acting',text:prefix+' голови Національної поліції України Анна Кравчук закликала бути обачними.'},
          {...post,id:'deputy',text:'Заступниця міністра внутрішніх справ України Ірина Ткач поінформувала про зустріч.'}
        ]};
        const render=template=>{
          const r=archiveReport(snapshot,null,{period:template==='daily'?'24h':'7d',platform:'all',region:'all'},now);
          const doc=new DOMParser().parseFromString(templates[template],'text/html');
          fillReport(doc,template,r,snapshot,null);
          return doc;
        };
        return [render('daily').querySelector('.spk-row-val').textContent.trim(),
          [...render('zvit').querySelectorAll('.person:not([hidden]) .p-name')].map(el=>el.textContent.trim())];
      });
    },{templates,post});
    for(const [index,[subject,names]] of speakersCheck.entries()){
      assert.equal(subject,'Рятувальники провели навчання.');
      assert.ok(names.includes('Голова ДСНС · Іван Коваль'));
      assert.ok(names.includes('Заступниця міністра · Ірина Ткач'));
      assert.ok(names.includes((index?'В.о.':'Т.в.о.')+' голови НПУ · Анна Кравчук'));
      assert.ok(!names.includes('Голова НПУ · Анна Кравчук'));
    }
    const coverageCheck=await page.evaluate(async({templates,post})=>{
      const {archiveReport}=await import('/archive-report.mjs');
      const {fillReport}=await import('/reports.mjs');
      const now=new Date('2026-10-30T12:00:00Z'), cases=[];
      const verified={...post,text:'У Львові рятувальники загасили пожежу. До гасіння залучили пожежного робота. Про це заявила речниця ДСНС України Анна Коваль.'};
      const supplies={...post,id:'delivery',origin:'general',platform:'facebook',text:'Партнери з Німеччини передали ДСНС два пожежні автомобілі.'};
      const film={...post,id:'video',origin:'general',platform:'youtube',text:'Державний секретар МВС Іван Петренко розповів про роботу ДСНС.',views:234};
      const analysis={assessments:{[post.id]:{status:'completed',version:'argus-dsns-v1',
        assessments:{relevance:{value:true},topic:{value:'innovation'},sentiment:{value:'negative'},critical:{value:true},risk:{value:'high'}}}}};
      for(const items of [[],[post],[verified,supplies,film]])for(const template of ['daily','zvit']){
        const snapshot={items}, scores=items.length===3?analysis:null;
        const r=archiveReport(snapshot,scores,{period:template==='daily'?'24h':'7d',platform:'all',region:'all'},now);
        const doc=new DOMParser().parseFromString(templates[template],'text/html');
        fillReport(doc,template,r,snapshot,scores);
        const walker=doc.createTreeWalker(doc.body,4),blank=[];
        while(walker.nextNode()){
          const value=walker.currentNode.textContent.trim(),parent=walker.currentNode.parentElement;
          if(!/^(?:—|Немає даних(?: за період)?|Не вказано)$/.test(value))continue;
          if(!parent.closest('[hidden], [style*="display: none"]'))blank.push([parent.tagName,parent.className,parent.parentElement.className,value]);
        }
        cases.push({template,posts:r.statistics.posts,blank});
      }
      return cases;
    },{templates,post});
    assert.equal(coverageCheck.length,6);
    for(const item of coverageCheck)assert.deepEqual(item.blank,[],item.template+' '+item.posts+' posts');
    const reputationCases=await page.evaluate(async({templates,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const unrelated=Array.from({length:6},(_,i)=>({id:'general:'+i,text:'GENERAL_RISK: пожежа на іноземному нафтоскладі.',
        tone:'not_applicable',risk:'high',complaint:true,at:'2026-10-30T11:00:00Z'}));
      const render=cases=>{
        const snapshot={items:cases.map(c=>({...post,id:c.id,origin:'general',text:c.text,published_at:c.at}))};
        const analysis={assessments:Object.fromEntries(cases.map(c=>[c.id,{status:'completed',version:'argus-dsns-v1',
          assessments:{sentiment:{value:c.tone},risk:{value:c.risk},complaint:{value:c.complaint},critical:{value:true}}}]))};
        const report=archiveReport(snapshot,analysis,{period:'7d',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
        const doc=new DOMParser().parseFromString(templates.zvit,'text/html');
        fillReport(doc,'zvit',report,snapshot,analysis);
        return [...doc.querySelectorAll('.ri')].filter(el=>el.style.display!=='none').map(el=>el.textContent);
      };
      return {unrelated:render(unrelated),mixed:render([...unrelated,
        {id:'criticism',text:'DSNS_CRITICISM: критика дій ДСНС.',tone:'negative',risk:'medium',complaint:false,at:'2026-10-30T10:00:00Z'},
        {id:'complaint',text:'DSNS_COMPLAINT: повідомлення про скаргу на реагування ДСНС.',tone:'neutral',risk:'low',complaint:true,at:'2026-10-30T09:00:00Z'},
        {id:'urgent',text:'URGENT_EVENT: ДСНС евакуює людей.',tone:'neutral',risk:'high',complaint:false,at:'2026-10-30T08:00:00Z'},
        {id:'uncertain',text:'UNCERTAIN_COMPLAINT: непевна оцінка скарги.',tone:null,risk:'high',complaint:true,at:'2026-10-30T07:00:00Z'},
      ])};
    },{templates,post});
    assert.equal(reputationCases.unrelated.length,1);
    assert.match(reputationCases.unrelated[0],/репутаційного ризику/);
    assert(reputationCases.mixed[0].includes('DSNS_CRITICISM'));
    assert(reputationCases.mixed[1].includes('DSNS_COMPLAINT'));
    assert.equal(reputationCases.mixed.length,2);
    assert(reputationCases.mixed.every(text=>!text.includes('GENERAL_RISK')&&!text.includes('URGENT_EVENT')&&!text.includes('UNCERTAIN_COMPLAINT')));
    console.log('PASS: weekly reputation blocks exclude unrelated and uncertain risks before the evidence cap; applicable DSNS criticism and complaints retain source excerpts');
    const frame=page.frameLocator('iframe');
    const width=Number(process.env.REPORT_VIEWPORT||1440);
    async function verifyLayout(template) {
      const child=frame.locator('.page').first();
      const dimensions=await child.evaluate((el,key)=>{
        const doc=el.ownerDocument, view=doc.defaultView;
        const rect=el.getBoundingClientRect();
        return {width:rect.width,viewport:doc.documentElement.clientWidth,scroll:doc.documentElement.scrollWidth,
          font:Number(getComputedStyle(el.querySelector(key==='daily'?'.post-text':'.m-lbl')).fontSize.replace('px','')),
          body:doc.body.getBoundingClientRect().height, frame:view.innerHeight};
      },template);
      if(width<=800){
        assert(dimensions.width<=dimensions.viewport,JSON.stringify(dimensions));
        assert(dimensions.scroll<=dimensions.viewport+1,JSON.stringify(dimensions));
        assert(dimensions.font>=13,JSON.stringify(dimensions));
        assert(dimensions.frame>=dimensions.body,JSON.stringify(dimensions));
        assert(await page.locator('body').evaluate(el=>el.scrollWidth<=document.documentElement.clientWidth+1));
        const targets=await page.getByRole('button').evaluateAll(controls=>controls.map(el=>el.getBoundingClientRect().height));
        assert(targets.every(value=>value>=44),JSON.stringify(targets));
      } else {
        assert(dimensions.width>794 && dimensions.width<=1150,JSON.stringify(dimensions));
        assert(dimensions.scroll<=dimensions.viewport+1,JSON.stringify(dimensions));
        if(template==='daily')assert(await child.evaluate(el=>{
          const grid=el.querySelector('.cards').getBoundingClientRect();
          return [...el.querySelectorAll('.card-val')].every(v=>v.getBoundingClientRect().right<=grid.right+1 && v.scrollWidth<=v.clientWidth+1);
        }));
      }
      await page.emulateMedia({media:'print'});
      assert.equal(await child.evaluate(el=>el.getBoundingClientRect().width),794);
      await page.emulateMedia({media:'screen'});
    }
    const generate=page.getByRole('button',{name:'Згенерувати довідку'});
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await frame.locator('.doc-title').waitFor();
    assert.equal(await frame.locator('.card-val').first().textContent(),'—');
    assert.equal(await frame.locator('.post-text').first().textContent(),'—');
    const blankEdit=page.getByRole('button',{name:'Редагувати',exact:true});
    const approve=page.getByRole('button',{name:'Затвердити та завантажити',exact:true});
    assert(await blankEdit.isVisible());assert(await approve.isVisible());
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.metrics').waitFor();
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await page.getByRole('button',{name:'Довідка за добу'}).click();
    await frame.locator('.doc-title').waitFor();
    await blankEdit.click();
    await frame.locator('.post-text').first().fill('Власний текст до генерації');
    const manualDownload=page.waitForEvent('download');
    await approve.click();
    const manualFile=await manualDownload;
    const manual=JSON.parse(fs.readFileSync(await manualFile.path(),'utf8'));
    assert.equal(manual.report.origin,'manual');
    assert(manual.html.includes('Власний текст до генерації'));
    assert.deepEqual(manual.sources,[]);
    await page.evaluate(()=>reports.update({items:[],snapshot_sha256:'c'.repeat(64)},null));
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await generate.click();
    assert.match(await page.getByRole('status').textContent(),/Завантаження/);
    await page.evaluate(()=>reports.update({items:[],snapshot_sha256:'d'.repeat(64)},null));
    await page.getByRole('button',{name:'Скасувати генерацію'}).click();
    await generate.waitFor();
    assert.match(await page.getByRole('status').textContent(),/скасовано/);
    await generate.click();
    await page.evaluate(()=>window.finishReportRead());
    await frame.locator('.post-text').first().filter({hasText:'SYNTHETIC'}).waitFor();
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    assert.equal(await frame.locator('.card-val').nth(2).textContent(),'100%');
    assert.equal(await frame.locator('.sent-neg').evaluate(el=>el.style.width),'100%');
    assert.equal(await frame.locator('.top5-label').first().textContent(),'Топ-5 тем дня');
    assert((await frame.locator('.inno-summary').textContent()).includes('SYNTHETIC'));
    assert.equal(await frame.locator('.sm-platform-card').count(),13);
    for(const label of ['RSS','YouTube','VK','OK','TikTok','Mail.ru','MAX','Сайти']){
      const platformCard=frame.getByText(label,{exact:true}).locator('..');
      assert.match(await platformCard.locator('.sm-total').textContent(),/Публікацій: 1/);
    }
    assert.equal(await frame.locator('.partner-donor-name').first().textContent(),'Фонд з TikTok');
    assert.match(await frame.locator('.civil-list li').first().textContent(),/паводке/);
    assert.doesNotMatch(await frame.locator('.enemy-card').first().textContent(),/паводке/);
    assert.match(await frame.locator('.prop-text').first().textContent(),/спростовуємо фейк/);
    await verifyLayout('daily');
    const edit=page.getByRole('button',{name:'Редагувати',exact:true});
    await edit.click();
    await frame.locator('.post-text').first().fill('Перевірений текст редактора');
    await page.getByRole('button',{name:'Завершити редагування'}).click();
    const downloadPromise=page.waitForEvent('download');
    await page.getByRole('button',{name:'Затвердити та завантажити'}).click();
    const download=await downloadPromise;
    const artifact=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(artifact.snapshot_sha256,'b'.repeat(64));assert.equal(artifact.sources[0].id,post.id);
    assert.equal(artifact.report.statistics.negative_percent,100);assert.equal(artifact.report.statistics.posts,13);
    assert.equal(artifact.status,'approved');assert(artifact.html.includes('Перевірений текст редактора'));assert(artifact.unresolved_fields.length>0);
    if(process.env.REPORT_SCREENSHOT)await page.screenshot({path:process.env.REPORT_SCREENSHOT,fullPage:true});
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:'13'}).waitFor();
    assert.equal(await frame.locator('.m-val').nth(4).textContent(),'1 (оцінено 1 із 13)');
    assert((await frame.locator('.ev').first().textContent()).includes('SYNTHETIC'));
    assert.match(await frame.locator('.person').filter({hasText:'Командувач НГУ'}).textContent(),/Іван Коваль/);
    await verifyLayout('zvit');
    await page.getByRole('button',{name:'Довідка за добу'}).click();
    await frame.locator('.post-text').first().filter({hasText:'Перевірений текст редактора'}).waitFor();
    assert.equal(await page.evaluate(()=>window.reportReads),2);
    await generate.click();
    await page.evaluate(()=>window.finishReportRead());
    await frame.locator('.post-text').first().filter({hasText:'SYNTHETIC'}).waitFor();
    assert.equal(await page.evaluate(()=>window.reportReads),3);
    // A failed refresh keeps the last filled document and its controls.
    await page.evaluate(()=>{window.finishReportRead=null;});
    await generate.click();
    await frame.locator('.post-text').first().filter({hasText:'SYNTHETIC'}).waitFor();
    await page.evaluate(()=>window.failReportRead());
    await page.getByRole('status').filter({hasText:'Drive timeout'}).waitFor();
    await frame.locator('.post-text').first().filter({hasText:'SYNTHETIC'}).waitFor();
    assert(await edit.isEnabled());

    // First visit, no full archive: the verified feed still fills both templates.
    await page.evaluate(async({post})=>{
      reports.clear();
      const main=document.getElementById('main'); main.replaceChildren();
      const m=await import('/reports.mjs');
      const timeout=()=>Promise.reject(new Error('Drive timeout'));
      window.reportScoreReads=0;
      const time=new Date(Date.now()-60000).toISOString();
      const original={...post,platform:'telegram',published_at:time,text:'ДСНС отримала гуманітарну допомогу. Про це повідомила речниця ДСНС Анна Коваль. Інноваційні технології для рятувальників.\nДонор: Благодійний фонд\nПередано: Генератор\nПроблема: Перебої живлення'};
      const head={sha:'a'.repeat(64)};
      window.reports=m.createReportsController(m.workspaceReportInputs({
        readArchive:timeout,readRecentFeed:async()=>({items:[{...original,text:'Скорочена стрічка ДСНС'}],head}),
        readRecentTail:async()=>({head,entries:[{row:original}]}),
        readAnalysis:async snapshot=>{
          window.reportScoreReads++;
          if(snapshot.items[0].text!==original.text)return null;
          return {assessments:{[post.id]:{status:'completed',version:'argus-dsns-v1',
            excerpt:'Очищений уривок',assessments:{sentiment:{value:'positive'},topic:{value:'prevention'}}}}};
        },
      },()=>{throw new Error('unexpected logout');},async()=>null));
      reports.update({items:[]},null);reports.mount(main);
    },{post});
    assert.equal(await page.evaluate(()=>window.reportScoreReads),0);
    await generate.click();
    await frame.locator('.post-text').first().filter({hasText:'Очищений уривок'}).waitFor();
    assert.equal(await frame.locator('.spk-name').first().textContent(),'Анна Коваль');
    assert.equal(await frame.locator('.partner-donor-name').first().textContent(),'Благодійний фонд');
    assert.equal(await frame.locator('.partner-row-val').first().textContent(),'Генератор');
    assert((await frame.locator('.inno-row-content').nth(1).textContent()).includes('Перебої живлення'));
    assert((await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent()).includes('Очищений уривок'));
    assert((await frame.locator('.sm-total').first().textContent()).includes('Публікацій: ≥ 1'));
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('table.nt').first().locator('tbody tr').first().filter({hasText:'Очищений уривок'}).waitFor();
    assert.equal(await page.evaluate(()=>window.reportScoreReads),1);
    assert(await approve.isDisabled());
    const periods=await frame.locator('.ph-date').allTextContents();
    assert(periods.length>0 && periods.every(label=>label.includes('За завантаженими')));
    assert(await page.getByRole('button',{name:'Редагувати',exact:true}).isEnabled());

    // One click exposes both interim periods and replaces them with the full
    // week, even when the user switches to that period during replay.
    await page.evaluate(async({post})=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const m=await import('/reports.mjs');
      const row=(id,platform,age)=>({...post,id,platform,published_at:new Date(Date.now()-age).toISOString()});
      const recent=row('recent','vk',60000),older=row('older','facebook',3*86400000);
      window.archiveReads=0;
      window.reports=m.createReportsController(m.workspaceReportInputs({
        readArchive:()=>{window.archiveReads++;return new Promise(resolve=>{
          window.completeArchive=()=>resolve({items:[recent,older],snapshot_sha256:'a'.repeat(64)});
        });},
        readRecentFeed:async()=>({items:[recent]}),readAnalysis:async()=>null
      },()=>{throw Error("unexpected logout");}));
      reports.update({items:[]},null);reports.mount(main);
    },{post});
    await generate.click();
    await page.getByRole('status').filter({hasText:'Часткова довідка'}).waitFor();
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:'≥ 1'}).waitFor();
    await page.evaluate(()=>window.completeArchive());
    await frame.locator('.m-val').nth(1).filter({hasText:/^2\s*$/}).waitFor();
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    await page.getByRole('button',{name:'Довідка за добу'}).click();
    await frame.locator('.sm-platform-card').filter({hasText:'VK'}).filter({hasText:'Публікацій: 1'}).waitFor();
    assert.equal(await page.evaluate(()=>window.archiveReads),1);

    // A later workspace refresh must rescue an untouched partial draft after
    // its original replay failed, without mistaking a compact base for full data.
    await page.evaluate(async({post})=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const {createReportsController}=await import('/reports.mjs');
      const now=Date.now(),row=(id,age)=>({...post,id,published_at:new Date(now-age).toISOString()});
      const recent=row('recovered-recent',60000),older=row('recovered-older',3*86400000);
      window.recoveredArchive={items:[recent,older,row('after-cutoff',-60000)]};
      window.recoveredAnalysis={updated_at:new Date(now).toISOString(),assessments:{[recent.id]:{status:'completed',version:'argus-dsns-v1',
        assessments:{sentiment:{value:'positive'},topic:{value:'rescue'}}}}};
      window.recoveredStaleAnalysis={...window.recoveredAnalysis,updated_at:new Date(now-3600000).toISOString()};
      window.recoveryReads=0;
      window.reports=createReportsController(async()=>{
        window.recoveryReads++;
        return {snapshot:{items:[recent],partial:true},analysis:window.recoveredAnalysis,
          completeArchive:async()=>{throw new Error('Original replay timed out');}};
      });
      reports.update({items:[]},null);reports.mount(main);
    },{post});
    await generate.click();
    await page.getByRole('status').filter({hasText:'Original replay timed out'}).waitFor();
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:'≥ 1'}).waitFor();
    const originalPeriod=await frame.locator('.ph-date').first().textContent();
    await page.evaluate(()=>reports.update(window.recoveredArchive,null));
    assert.equal(await frame.locator('.m-val').nth(1).textContent(),'≥ 1');
    await page.evaluate(()=>reports.update(window.recoveredArchive,null,{completeAt:Date.now()-3600000}));
    assert.equal(await frame.locator('.m-val').nth(1).textContent(),'≥ 1');
    await page.evaluate(()=>reports.update({...window.recoveredArchive,live_degraded:'page_read_http_408'},null,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.m-val').nth(1).textContent(),'≥ 1');
    // An older cached analysis timestamp must not strand the larger verified archive.
    await page.evaluate(()=>reports.update(window.recoveredArchive,window.recoveredStaleAnalysis,{completeAt:Date.now()}));
    await frame.locator('.m-val').nth(1).filter({hasText:/^2\s*$/}).waitFor();
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    assert.equal(await frame.locator('.ph-date').first().textContent(),originalPeriod.replace(' · За завантаженими публікаціями',''));
    await page.evaluate(()=>reports.update(window.recoveredArchive,window.recoveredAnalysis,{completeAt:Date.now()}));
    await page.getByRole('button',{name:'Довідка за добу'}).click();
    await frame.locator('.card-val').nth(1).filter({hasText:'100%'}).waitFor();
    assert.equal(await page.evaluate(()=>window.recoveryReads),1);
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:/^2\s*$/}).waitFor();
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    const editedMetric=frame.locator('.m-val').nth(1).locator('[data-report-field]').first();
    await editedMetric.fill('Ручне значення');
    await page.evaluate(()=>reports.update({...window.recoveredArchive,items:[]},null,{completeAt:Date.now()}));
    assert.equal(await editedMetric.textContent(),'Ручне значення');

    // Leaving the report must not strand an untouched partial draft. Completion
    // while another tab is open keeps the selected template and original cutoff.
    async function navigationDraft(){
      await page.evaluate(async({post})=>{
        reports.clear();const main=document.getElementById('main');main.replaceChildren();
        const {createReportsController}=await import('/reports.mjs');
        const now=Date.now(),row=(id,age)=>({...post,id,published_at:new Date(now-age).toISOString()});
        const recent=row('navigation-recent',60000);
        window.navigationArchive={items:[recent,row('navigation-older',3*86400000),row('navigation-future',-60000)]};
        window.navigationReads=0;
        window.reports=createReportsController(async(_current,_refresh,_preview,_signal,cutoff)=>{
          window.navigationReads++;window.navigationCutoff=cutoff.toISOString();
          return {snapshot:{items:[recent],partial:true},analysis:null,warning:'Partial navigation fixture'};
        });
        reports.update({items:[]},null);reports.mount(main);
      },{post});
      await generate.click();
      await page.getByRole('status').filter({hasText:'Partial navigation fixture'}).waitFor();
      await page.getByRole('button',{name:'Огляд за тиждень'}).click();
      await frame.locator('.m-val').nth(1).filter({hasText:'≥ 1'}).waitFor();
    }
    async function leaveCompleteReturn(){
      await page.evaluate(()=>{
        const main=document.getElementById('main');main.replaceChildren();
        reports.update(window.navigationArchive,null,{completeAt:Date.now()});
        reports.mount(main);
      });
    }
    await navigationDraft();
    const navigationPeriod=await frame.locator('.ph-date').first().textContent();
    await leaveCompleteReturn();
    await frame.locator('.m-val').nth(1).filter({hasText:/^2\s*$/}).waitFor();
    assert.equal(await page.getByRole('button',{name:'Огляд за тиждень'}).getAttribute('aria-pressed'),'true');
    assert.equal(await frame.locator('.ph-date').first().textContent(),navigationPeriod.replace(' · За завантаженими публікаціями',''));
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    assert.equal(await page.evaluate(()=>window.navigationReads),1);
    const completedExport=page.waitForEvent('download');
    await page.getByRole('button',{name:'Затвердити та завантажити'}).click();
    const completedDownload=await completedExport;
    const completedArtifact=JSON.parse(fs.readFileSync(await completedDownload.path(),'utf8'));
    assert.equal(completedArtifact.report.generated_at,await page.evaluate(()=>window.navigationCutoff));
    assert.equal(completedArtifact.report.statistics.posts,2);

    // Partial archive data stays editable, but it cannot become a final document.
    // Full approvals are checked separately with the complete score fixture below.
    await navigationDraft();
    const printAction=page.getByRole('button',{name:'Друк',exact:true});
    assert(await approve.isDisabled());
    assert(await printAction.isDisabled());
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    await frame.locator('.m-val').nth(1).locator('[data-report-field]').first().fill('Збережене ручне значення');
    assert(await approve.isDisabled());
    await leaveCompleteReturn();
    await frame.locator('.m-val').nth(1).filter({hasText:'Збережене ручне значення'}).waitFor();
    assert.equal(await page.getByRole('button',{name:'Огляд за тиждень'}).getAttribute('aria-pressed'),'true');
    assert.equal(await page.evaluate(()=>window.navigationReads),1);
    assert(await approve.isDisabled());
    assert(await printAction.isDisabled());

    // Scores published after a complete draft must fill its untouched fields at
    // the original cutoff, without another archive/provider read. Old and future
    // publications remain outside the window, and reviewed drafts are protected.
    async function completedScoreDraft(){
      await page.evaluate(async({post})=>{
        reports.clear();const main=document.getElementById('main');main.replaceChildren();
        const {createReportsController}=await import('/reports.mjs');
        const now=Date.now(),row=(id,age)=>({...post,id,text:id,published_at:new Date(now-age).toISOString()});
        window.scoreArchive={items:[row('score-today',60000),row('score-week',3*86400000),
          row('score-old',8*86400000),row('score-future',-60000)]};
        const score=tone=>({status:'completed',version:'argus-dsns-v1',
          assessments:{sentiment:{value:tone},topic:{value:'rescue'}}});
        window.outsideAnalysis={assessments:{'score-old':score('negative'),'score-future':score('negative')}};
        window.arrivingAnalysis={updated_at:new Date(now).toISOString(),assessments:{...window.outsideAnalysis.assessments,
          'score-today':score('positive'),'score-week':score('negative')}};
        window.staleAnalysis={updated_at:new Date(now-3600000).toISOString(),assessments:{'score-today':score('negative')}};
        window.completeScoreReads=0;
        window.reports=createReportsController(async(_current,_refresh,_preview,_signal,cutoff)=>{
          window.completeScoreReads++;window.completeScoreCutoff=cutoff.toISOString();
          return {snapshot:window.scoreArchive,analysis:null};
        });
        reports.update(window.scoreArchive,null,{completeAt:Date.now()});reports.mount(main);
      },{post});
      await generate.click();
      await frame.locator('.card-val').nth(1).filter({hasText:'Без оцінки'}).waitFor();
    }
    await completedScoreDraft();
    await page.evaluate(async post=>{
      reports.clear();
      const main=document.getElementById('main');main.replaceChildren();
      const {createReportsController}=await import('/reports.mjs');
      const now=Date.now(),item={...post,platform:'instagram',source_id:'outlet',origin:'general',text:'ДСНС повідомила про навчання.',published_at:new Date(now-60000).toISOString()};
      window.sourceArchive={items:[item,{...item,sample:true,text:'Sample only'},
        {...item,id:'excluded'},{...item,id:'excluded',published_at:new Date(now-8*86400000).toISOString()}]};
      window.registered=[];window.registryReads=0;
      window.reports=createReportsController(async()=>{
        window.registryReads++;
        return {snapshot:window.sourceArchive,analysis:window.arrivingAnalysis};
      },()=>window.registered);
      reports.update(window.sourceArchive,window.arrivingAnalysis,{completeAt:Date.now()});reports.mount(main);
    },post);
    await generate.click();
    await frame.locator('.card-val').first().filter({hasText:/^0$/}).waitFor();
    const sourcePeriod=await frame.locator('.doc-date').textContent();
    await page.evaluate(()=>{
      window.registered=[{platform:'instagram',id:'outlet',category:'ЗМІ'}];
      reports.update(window.sourceArchive,null);
    });
    await frame.locator('.card-val').first().filter({hasText:/^1$/}).waitFor();
    assert.equal(await frame.locator('.doc-date').textContent(),sourcePeriod);
    await page.evaluate(()=>{
      const main=document.getElementById('main');main.replaceChildren();
      window.registered=[];reports.update(window.sourceArchive,null);reports.mount(main);
    });
    await frame.locator('.card-val').first().filter({hasText:/^0$/}).waitFor();
    assert.equal(await page.evaluate(()=>window.registryReads),1);
    await completedScoreDraft();
    const scorePeriod=await frame.locator('.doc-date').textContent();
    await page.evaluate(()=>reports.update(window.scoreArchive,window.outsideAnalysis,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.card-val').nth(1).textContent(),'Без оцінки');
    await page.evaluate(()=>reports.update(window.scoreArchive,window.arrivingAnalysis,{completeAt:Date.now()}));
    await frame.locator('.card-val').nth(1).filter({hasText:'100%'}).waitFor();
    assert.equal(await frame.locator('.card-val').nth(2).textContent(),'0%');
    assert.match(scorePeriod,/Тональність щодо ДСНС визначено для 0 із 1\./);
    assert.equal(await frame.locator('.doc-date').textContent(),scorePeriod.replace('для 0 із 1. Без визначеної тональності — 1.','для 1 із 1.'));
    assert((await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent()).includes('score-today'));
    await page.evaluate(()=>reports.update({...window.scoreArchive},window.staleAnalysis,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.card-val').nth(1).textContent(),'100%');
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(3).filter({hasText:'50%'}).waitFor();
    assert.equal(await frame.locator('.m-val').nth(1).textContent(),'2');
    assert.equal(await page.evaluate(()=>window.completeScoreReads),1);

    for(const protectedState of ['untouched','edited','approved']){
      await completedScoreDraft();
      await page.getByRole('button',{name:'Огляд за тиждень'}).click();
      await frame.locator('.m-val').nth(1).filter({hasText:/^2\s*$/}).waitFor();
      const beforePeriod=await frame.locator('.ph-date').first().textContent();
      if(protectedState==='edited'){
        await page.getByRole('button',{name:'Редагувати',exact:true}).click();
        await frame.locator('.m-val').nth(3).locator('[data-report-field]').first().fill('Ручна оцінка');
      }else if(protectedState==='approved'){
        const approval=page.waitForEvent('download');
        await page.getByRole('button',{name:'Затвердити та завантажити'}).click();await approval;
      }
      await page.evaluate(()=>{
        const main=document.getElementById('main');main.replaceChildren();
        reports.update(window.scoreArchive,window.arrivingAnalysis,{completeAt:Date.now()});
        reports.mount(main);
      });
      await frame.locator('.m-val').nth(3).filter({hasText:protectedState==='untouched'?'50%':protectedState==='edited'?'Ручна оцінка':'Без оцінки'}).waitFor();
      assert.equal(await frame.locator('.ph-date').first().textContent(),beforePeriod);
      assert.equal(await page.getByRole('button',{name:'Огляд за тиждень'}).getAttribute('aria-pressed'),'true');
      assert.equal(await page.evaluate(()=>window.completeScoreReads),1);
      if(protectedState==='approved')assert(await page.getByRole('button',{name:'Завантажити затверджену довідку'}).isEnabled());
    }
    console.log('PASS: newly verified scores fill untouched complete reports at the original cutoff; outside-period scores, edits and approvals stay protected without extra archive reads');

    // Late publications can fill completed reports without new model scores.
    // The cutoff and selected period survive both background and route changes.
    await completedScoreDraft();
    const frozen=(await frame.locator('.doc-date').textContent()).split('\n')[0];
    await page.evaluate(()=>{
      const [first]=scoreArchive.items;
      const late=(id,text,age=300000)=>({...first,id,text,origin:'general',
        published_at:new Date(Date.parse(completeScoreCutoff)-age).toISOString()});
      window.lateArchive={items:[...scoreArchive.items,
        late('speaker','Про це розповіла Суспільному речниця ДСНС Анна Коваль.'),
        late('app','ДСНС нагадала, що застосунок інформує про небезпечні погодні явища.'),
        late('thanks','Огляд. Містяни подякували рятувальникам ДСНС за допомогу.'),
        late('complaint','Жителі подали скаргу на дії працівників ДСНС.'),
        late('request','Редакція надіслала запити до ДСНС та міської ради.',3*86400000),
        late('future','Речник ДСНС Петро Коваль пояснив подію.',-60000)]};
      reports.update(lateArchive,null,{completeAt:Date.now()});
    });
    await frame.locator('.spk-name').first().filter({hasText:'Анна Коваль'}).waitFor({timeout:5000});
    assert.equal((await frame.locator('.doc-date').textContent()).split('\n')[0],frozen);
    assert.match(await frame.locator('.doc-date').textContent(),/Тональність щодо ДСНС визначено для 0 із 5/);
    assert.match(await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent(),/подякували рятувальникам ДСНС/);
    assert.match(await frame.locator('.pn-col').last().locator('.pn-card-title').first().textContent(),/позиція автора/);
    assert.match(await frame.locator('.crisis-quote').first().textContent(),/подали скаргу/);
    assert.match(await frame.locator('.inno-row-content').nth(1).textContent(),/Попередження про небезпечні погодні явища/);
    await page.getByRole('button',{name:'Огляд за тиждень'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:/^7\s*$/}).waitFor({timeout:5000});
    assert.match(await frame.locator('table.nt').first().textContent(),/Публічна подяка/);
    assert.match(await frame.locator('table.nt').last().textContent(),/Публічна скарга/);
    assert.match(await frame.locator('.ri').first().textContent(),/подали скаргу/);
    assert.match(await frame.locator('.box-hd.yel').locator('..').textContent(),/надіслала запити/);
    await page.evaluate(()=>{
      const main=document.getElementById('main');main.replaceChildren();
      const rows=Array.from({length:5},(_,i)=>({...lateArchive.items[0],id:'brief'+i,reach:100+i,
        text:'Заступниця міністра внутрішніх справ Олена Коваль поінформувала про подію '+i+'.'}));
      const snapshot={items:[...lateArchive.items,...rows]};
      const scores={assessments:{brief0:{status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value:'positive'}}}}};
      reports.update(snapshot,scores,{completeAt:Date.now()});reports.mount(main);
    });
    await frame.locator('.m-val').nth(1).filter({hasText:/^12\s*$/}).waitFor({timeout:5000});
    const deputy=frame.locator('.person').filter({hasText:'Олена Коваль'}).first();
    assert.equal(await deputy.locator('.bi:visible').count(),5);
    assert.deepEqual((await deputy.locator('.val').allTextContents()).map(v=>v.trim()),['5','≥ 104']);
    assert.match(await frame.locator('table.nt').first().textContent(),/Тему не визначено.*подію 0/);
    assert.equal(await page.evaluate(()=>window.completeScoreReads),1);
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    await frame.locator('.m-val').nth(1).locator('[data-report-field]').first().fill('Перевірено');
    await page.evaluate(()=>reports.update(lateArchive,null,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.m-val').nth(1).textContent(),'Перевірено');
    console.log('PASS: both templates refresh late in-period evidence without model ratings, preserve reviewed edits and include untagged scores');

    // A failed first click keeps the scrubbed form visible for a retry.
    await page.evaluate(async()=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const m=await import('/reports.mjs');
      window.reports=m.createReportsController(async()=>{throw new Error('Drive timeout');});
      reports.update({items:[]},null);reports.mount(main);
    });
    await generate.click();
    await page.getByRole('status').filter({hasText:'Drive timeout'}).waitFor();
    await frame.locator('.doc-title').waitFor();
    assert.equal(await frame.locator('.card-val').first().textContent(),'—');
    assert.equal(await frame.locator('.post-text').first().textContent(),'—');
    await page.evaluate(()=>{reports.clear();document.getElementById('main').replaceChildren();reports.mount(document.getElementById('main'));});
    assert(await page.getByText('Увійдіть, щоб відкрити архів.').isVisible());
    assert.equal(external,0);assert.deepEqual(errors,[]);
    console.log(JSON.stringify({templates:results,preview:true,editing:true,approvalExport:true,logoutClears:true,externalRequests:external}));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
