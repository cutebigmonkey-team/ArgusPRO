// Browser integration test. Install playwright in the test environment; no live data.
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const dailyTemplate=fs.readFileSync(path.join(root,'frontend/web/report-templates/daily.html'),'utf8');
const csp=fs.readFileSync(path.join(root,'frontend/cloud/workspace.html'),'utf8').match(/<meta http-equiv="Content-Security-Policy"[^>]+>/i)[0];
const post={id:'test:1',platform:'rss',source_name:'Тестове джерело',origin:'dsns',url:'https://example.org/source',text:'SYNTHETIC <img src=x onerror=alert(1)> publication',published_at:'2026-10-30T10:00:00Z',files:[]};
const report={filters:{period:'24h',platform:'all',region:'all',dsns:false,start:1793275200,end:1793361600},
  statistics:{posts:1,assessed:1,sources:1,positive:0,neutral:0,negative:1,sentiment_classified:1,positive_neutral_percent:0,negative_percent:100,critical:1,complaints:1,resonance:0,engagement:null},
  evidence:{positive:[],negative:['test:1'],critical:['test:1'],complaints:['test:1'],resonance:[],innovation:[],partners:[]},
  topics:[{topic:'fire',count:1,post_id:'test:1'}],platforms:[{platform:'rss',posts:1}],generated_at:'2026-10-30T12:00:00Z',status:'draft',note:'Synthetic test only'};
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
  try {
    const context=await browser.newContext({viewport:{width:Number(process.env.REPORT_VIEWPORT||1440),height:1000},acceptDownloads:true});
    let external=0;const errors=[],requestedTemplates=new Set();
    await context.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='argus-test.invalid'){external++;return route.abort();}
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="utf-8">'+csp+'<link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/workspace.css"><main id="main"></main>'});
      const relative=url.pathname.slice(1),folder=relative.startsWith('report-templates/')||relative==='styles.css'?'frontend/web':'frontend/cloud';
      if(/^report-templates\/.*\.html$/.test(relative))requestedTemplates.add(relative);
      const file=path.resolve(root,folder,relative);
      if(!file.startsWith(path.join(root,folder)+path.sep)||!fs.existsSync(file))return route.fulfill({status:404});
      return route.fulfill({path:file,contentType:file.endsWith('.mjs')?'text/javascript':file.endsWith('.svg')?'image/svg+xml':file.endsWith('.webp')?'image/webp':file.endsWith('.css')?'text/css':'text/html'});
    });
    const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
    await page.goto('https://argus-test.invalid/');
    const result=await page.evaluate(async({dailyTemplate,post,report})=>{
      const m=await import('/reports.mjs');
      const source=new DOMParser().parseFromString(dailyTemplate,'text/html');
      const masthead=()=>[...source.querySelectorAll('.doc-header .doc-title,.doc-header .doc-org')].map(e=>e.textContent.trim());
      const styles=source.querySelector('style').textContent;
      m.fillReport(source,'daily',report,{items:[post]});
      const invalid=new DOMParser().parseFromString(dailyTemplate,'text/html');
      m.fillReport(invalid,'daily',report,{items:[{...post,url:'javascript:alert(1)'}]});
      const result={masthead:masthead(),stylesSame:styles===source.querySelector('style').textContent,
        unsafeLinks:[...invalid.querySelectorAll('a[href]')].some(a=>!/^https?:$/.test(a.protocol)),
        evidence:source.body.textContent.includes('SYNTHETIC <img src=x onerror=alert(1)>'),
        fakeNames:source.body.textContent.includes('Хорунжий Олександр'),fakeNumbers:source.body.textContent.includes('47 вибухонебезпечних'),
        unknown:!!source.querySelector('[data-review="true"]'),
        injectedImages:source.querySelectorAll('img[src="x"]').length};
      const latest={items:[{...post,text:'У Луцьку рятувальники залучили пожежного робота до гасіння пожежі. '+post.text,
        published_at:new Date(Date.now()-60000).toISOString()}],snapshot_sha256:'b'.repeat(64)};
      const platforms=['telegram','facebook','instagram','threads','x','tiktok','vk','ok','youtube','mailru','max','website'];
      for(const platform of platforms){
        latest.items.push({...post,id:'mixed:'+platform,platform,origin:'general',text:platform==='tiktok'?'ДСНС отримала гуманітарну допомогу.\nДонор: Фонд з TikTok':'Огляд дня',
          views:24,published_at:latest.items[0].published_at});
        const entry=latest.items.at(-1);
        // The official RSS account is not a news outlet. Give the independent
        // publisher an explicit newsroom identity in the complete fixture.
        if(platform==='website')Object.assign(entry,{category:'media'});
        if(platform==='vk')Object.assign(entry,{source_name:'МЧС России',text:'Опубликована сводка о паводке в России.'});
        if(platform==='facebook')Object.assign(entry,{origin:'dsns',text:'ДСНС: спростовуємо фейк. Його поширили російські медіа.'});
      }
      window.reportReads=0;
      const analysis={updated_at:new Date().toISOString(),assessments:{[post.id]:{version:'argus-dsns-v1',
        status:'completed',assessments:{sentiment:{value:'negative'},topic:{value:'innovation'},relevance:{value:true},
          complaint:{value:true},critical:{value:false}}}}};
      window.reports=m.createReportsController(async()=>{window.reportReads++;await new Promise((resolve,reject)=>{window.finishReportRead=resolve;window.failReportRead=()=>reject(new Error("Drive timeout"));});return {snapshot:latest,analysis};});
      reports.update({items:[]},null);
      reports.mount(document.getElementById('main'));
      return result;
    },{dailyTemplate,post,report});
    assert.deepEqual(result.masthead,['Державний центр управління в надзвичайних ситуаціях','Щоденна аналітична довідка']);
    assert(result.stylesSame,'daily CSS');
    assert(!result.fakeNames);assert(!result.fakeNumbers);assert(result.unknown);
    assert(result.evidence);assert.equal(result.injectedImages,0);assert.equal(result.unsafeLinks,false);
    const toneCases=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const render=(values,text=post.text)=>{
        const items=[...values.map((value,i)=>({...post,id:'tone:'+i})),{...post,id:'unassessed',text}];
        const analysis={assessments:Object.fromEntries(values.map((value,i)=>['tone:'+i,{
          status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value},critical:{value:i===0},
            complaint:{value:false},resonance:{value:false}}}]))};
        const snapshot={items,partial:true};
        const report=archiveReport(snapshot,analysis,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
        const daily=new DOMParser().parseFromString(dailyTemplate,'text/html');
        fillReport(daily,'daily',report,snapshot,analysis);
        return {header:daily.querySelector('.doc-date').textContent,
          negative:daily.querySelectorAll('.pn-empty .card-val')[1].textContent,
          coverage:daily.querySelector('.tone-coverage').textContent,totals:daily.querySelector('.pn-empty')?.textContent,
          plots:[...daily.querySelectorAll('.tone-plot')].map(fig=>fig.className),
          general:report.statistics.post_tone,note:daily.querySelector('.tone-note')?.textContent,
          service:[...daily.querySelectorAll('.tone-service .tone-count')].map(el=>el.textContent),
          checks:[...daily.querySelectorAll('.tone-checks .tone-count')].map(el=>el.textContent),
          serviceCaption:daily.querySelector('.tone-service .tone-caption')?.textContent,
          urgent:daily.querySelectorAll('.foreign .urgent-notice').length,
          reputation:daily.querySelectorAll('.risks .crisis-card,.responses .crisis-quote').length,
          neutral:report.statistics.neutral,critical:report.statistics.critical};
      };
      return {single:render(['neutral','not_applicable']),notApplicable:render(['not_applicable','not_applicable','not_applicable']),
        uncertain:render(['not_applicable',null]),negative:render(['negative','not_applicable']),none:render([]),
        blank:render([],'https://example.org/item')};
    },{dailyTemplate,post});
    assert.equal(toneCases.notApplicable.negative,'Без оцінки');
    assert.equal(toneCases.notApplicable.urgent,1);
    assert.equal(toneCases.notApplicable.reputation,0);
    assert.equal(toneCases.notApplicable.critical,1);assert.equal(toneCases.notApplicable.neutral,0);
    assert.match(toneCases.notApplicable.coverage,/отримали позначку «Не застосовується»/iu);
    assert.equal(toneCases.uncertain.negative,'Без оцінки');
    assert.match(toneCases.uncertain.coverage,/не застосовується, — 1.*Невизначене ставлення — 1/iu);
    assert.equal(toneCases.negative.negative,'100%');
    assert.deepEqual(toneCases.notApplicable.checks,['3','1']);
    assert.deepEqual(toneCases.notApplicable.service,[]);
    assert.deepEqual(toneCases.negative.service,['0','0','1']);
    assert.match(toneCases.negative.coverage,/ставлення до ДСНС негативне/);
    assert.equal(toneCases.none.negative,'Без оцінки');
    assert.match(toneCases.none.coverage,/немає підтверджених оцінок TypeSafe/iu);
    assert.deepEqual(toneCases.none.plots,['tone-plot tone-general']);
    assert.equal(toneCases.none.general.estimated,1);
    assert.equal(toneCases.none.general.unclassified,0);
    assert.match(toneCases.none.note,/Попередніх оцінок — 1/);
    assert.deepEqual(toneCases.blank.plots,[]);
    assert.equal(toneCases.blank.general.unclassified,1);
    assert.match(toneCases.blank.note,/Без тексту — 1/);
    assert.equal(toneCases.single.serviceCaption,'TypeSafe · оцінено 1 із 2 перевірених');
    assert.deepEqual(toneCases.single.service,['0','1','0']);
    assert.match(toneCases.single.header,/«Всі пости»Уточнюється«ДСНС ресурси»3/);
    assert.match(toneCases.single.header,/За завантаженими публікаціями/);
    assert.match(toneCases.single.header,/Усього публікацій3/);
    assert.doesNotMatch(toneCases.single.header,/Тональність щодо ДСНС/);
    assert.match(toneCases.single.coverage,/Без перевірки TypeSafe — 1/);
    // The text classifier and the checks of attitude towards DSNS have
    // independent denominators. Verify the actual chart widths and narrative.
    const plotChecks=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const example=(positives,neutral,negative,extra,labels,additional={})=>{
        const texts=['Дякую вам за допомогу!','Сьогодні на засіданні обговорили питання роботи комісії.',
          'Страшна трагедія. Загинули люди у жахливій пожежі.',''];
        const items=[positives,neutral,negative,extra].flatMap((n,index)=>Array.from({length:n},(_,i)=>
          ({...post,id:'test-'+index+'-'+i,text:texts[index],...(index===3?additional:{})})));
        const assessments=Object.fromEntries(labels.map((value,i)=>[items[i].id,{
          status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value},
            complaint:{value:false},resonance:{value:i===0},...(i<2?{critical:{value:false}}:{})}}]));
        const r=archiveReport({items},{assessments},{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
        const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
        fillReport(doc,'daily',r,{items},{assessments});
        const fields=q=>[...doc.querySelectorAll(q)].map(el=>el.textContent);
        return {general:fields('.tone-general .tone-share'),scores:fields('.tone-service .tone-share'),
          checks:fields('.tone-checks .tone-share'),title:fields('.tone-caption'),
          bars:[...doc.querySelectorAll('.tone-bar')].map(el=>parseFloat(el.style.width)),
          note:fields('.tone-note')[0],flags:fields('.pn-priority')[0],text:doc.body.textContent};
      };
      return {checked:example(1,5,4,10,Array(3).fill('not_applicable')),
        scored:example(2,6,6,6,['negative','neutral','neutral','not_applicable']),
        recovered:example(0,1,0,1,['not_applicable'],{
          text:'У місті відбулися заходи з нагоди дня міста.',content:'Дякую вам за допомогу!'}),
        near:example(1,27,26,6,[]),single:example(0,1,0,0,[]),noResults:example(0,0,0,0,[])};
    },{dailyTemplate,post});
    assert.deepEqual(plotChecks.checked.general,['10,0 %','50,0 %','40,0 %']);
    assert.deepEqual(plotChecks.checked.checks,['15,0 %','85,0 %']);
    assert.deepEqual(plotChecks.checked.bars,[10,50,40,15,85]);
    assert.match(plotChecks.checked.title[0],/10 із 20 \(50,0 %\)/);
    assert.match(plotChecks.checked.flags,/1 із 3 \(33,3 %\).*Скарг.*перевірено 3.*Критичних.*перевірено 2/);
    assert.match(plotChecks.checked.note,/найбільше нейтральних/);
    assert.match(plotChecks.checked.note,/Без тексту — 10/);
    assert.doesNotMatch(plotChecks.checked.note,/Попередніх оцінок/);
    assert.deepEqual(plotChecks.scored.checks,[]);
    assert.deepEqual(plotChecks.scored.scores,['0,0 %','66,7 %','33,3 %']);
    assert.match(plotChecks.scored.title[1],/3 із 4 перевірених/);
    assert.match(plotChecks.scored.note,/порівну — по 6/);
    assert.doesNotMatch(plotChecks.scored.note,/за заголовком/i);
    assert.deepEqual(plotChecks.recovered.general,['50,0 %','50,0 %','0,0 %']);
    assert.match(plotChecks.recovered.note,/За заголовком або фрагментами тексту оцінено 1 із 2/);
    assert.deepEqual(plotChecks.recovered.scores,[]);
    assert.deepEqual(plotChecks.recovered.checks,['50,0 %','50,0 %']);
    assert.match(plotChecks.near.note,/майже порівну \(27 і 26\)/);
    assert.match(plotChecks.single.note,/Єдиний оцінений текст має нейтральний тон/);
    assert.doesNotMatch(plotChecks.single.note,/Попередніх оцінок|Без тексту/);
    assert.deepEqual(plotChecks.noResults.bars,[]);
    for(const check of Object.values(plotChecks))assert.doesNotMatch(check.text,/NaN|Infinity|undefined/);
    const measured=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const items=[
        {...post,id:'general',origin:'general',platform:'telegram',text:'ДСНС попереджає про штормовий вітер.',
          engagement:{likes:12,comments:2,views:100}},
        {...post,id:'official',origin:'dsns',platform:'youtube',statistics:{viewCount:52,commentCount:0}},
        {...post,id:'missing',origin:'general',platform:'rss'}
      ];
      const render=items=>{
        const result=archiveReport({items},null,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
        const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
        fillReport(doc,'daily',result,{items},null);
        return {totals:[...doc.querySelectorAll('tfoot .sm-metrics')].map(el=>el.textContent),
          summary:doc.querySelector('.sm-info').textContent,detail:doc.querySelector('.pn-priority').textContent,
          source:doc.querySelector('.discussion-card a')?.href,risks:doc.querySelectorAll('.crisis-card,.tone-service').length};
      };
      return [render(items),render([items[0]]),render([items[2]])];
    },{dailyTemplate,post});
    assert.deepEqual(measured[0].totals,['≥ 14','≥ 2','≥ 152']);
    assert.match(measured[0].summary,/коментарі є для 2 із 3 дописів, про перегляди — для 2/);
    assert.match(measured[0].detail,/прямою згадкою ДСНС.*— 1.*реакцій — щонайменше 12.*коментарів — щонайменше 2/);
    assert.equal(measured[0].source,post.url);
    assert.equal(measured[0].risks,0);
    assert.deepEqual(measured[1].totals,['14','2','100']);
    assert.deepEqual(measured[2].totals,['н/д','н/д','н/д']);
    const topical=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const items=[
        {...post,id:'article',origin:'general',text:'ГУДСНС повідомило про пожежу. Врятовано двох людей.'},
        {...post,id:'unit',origin:'general',text:'Рятувальники ДПРЧ нагадали про правила безпеки.'},
        {...post,id:'social',origin:'general',platform:'telegram',text:'ГСЧС Украины. В здании произошел пожар.'},
        {...post,id:'self',text:'ДСНС опублікувала звіт.'}
      ];
      const r=archiveReport({items},null,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
      fillReport(doc,'daily',r,{items},null);
      const value=q=>doc.querySelector(q)?.textContent;
      return {media:value('.media-mentions .card-val'),origin:value('.origin-note'),link:doc.querySelector('.origin-note a')?.href,
        counts:[...doc.querySelectorAll('.topic-list strong')].map(el=>el.textContent),summary:value('.daily-topics'),note:value('.topic-note')};
    },{dailyTemplate,post});
    assert.equal(topical.media,'1');
    assert.match(topical.origin,/«Всіх постах» — 2, з них у ЗМІ — 1.*без прямої згадки ДСНС — 1/);
    assert.equal(topical.link,post.url);
    assert.deepEqual(topical.counts,['2','1','1']);
    assert.match(topical.summary,/для 3 із 4 публікацій.*Публікацій із кількома темами — 1/);
    assert.match(topical.note,/Теми можуть перетинатися/);
    const support=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const items=['Рятувальники ДСНС залучили 6 одиниць техніки.',
        'ДСНС розробили проєкт «Безпечний двір» за підтримки ЮНІСЕФ.', 'Огляд дня']
        .map((text,i)=>({...post,id:'case'+i,url:'https://example.org/item/'+i,platform:i===2?'rss':'telegram',
          text,published_at:'2026-10-30T10:59:00Z',...(i===1?{comments_count:2}:{})}));
      const r=archiveReport({items},null,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
      fillReport(doc,'daily',r,{items},null);
      const field=q=>doc.querySelector(q)?.textContent;
      return {intro:field('.platform-intro'),coverage:field('.sm-info'),tech:field('.technologies'),
        aid:field('.deliveries'),links:[...doc.querySelectorAll('.technologies a,.deliveries a')].map(el=>el.href)};
    },{dailyTemplate,post});
    assert.match(support.intro,/61 хв/);
    assert.match(support.coverage,/Telegram.*коментарі для 1 із 2/);
    assert.match(support.tech,/Залучення техніки ДСНС.*6 одиниць/);
    assert.match(support.aid,/Підтримка проєкту.*ЮНІСЕФ.*передачі майна/);
    assert.deepEqual(support.links,['https://example.org/item/0','https://example.org/item/1']);
    // Two sources can have identical feedback excerpts. Link metrics to
    // the originating post even if the excerpt omits the first sentence.
    const complaintRows=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const text='Жителі подали скаргу на дії працівників ДСНС.';
      const snapshot={items:[
        {...post,id:'a',url:'https://example.org/a',text:'Огляд міських новин. '+text,likes:13},
        {...post,id:'b',url:'https://example.org/b',text,likes:24}
      ]};
      const at=Date.parse(post.published_at),comments=new Map([['a',new Map([['one',at],['two',at]])]]);
      const score=value=>({status:'completed',version:'argus-dsns-v1',assessments:{risk:{value}}});
      const analysis={assessments:{a:score('high'),b:score('low')}};
      const report=archiveReport(snapshot,analysis,{period:'24h',platform:'all',region:'all'},
        new Date('2026-10-30T12:00:00Z'),[],comments);
      const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
      fillReport(doc,'daily',report,snapshot,analysis);
      return [...doc.querySelectorAll('.crisis-quote')].map(el=>({
        source:el.closest('p').querySelector('a[href]').href,quote:el.textContent,
        metrics:el.closest('p').querySelector('.note')?.textContent
      })).sort((a,b)=>a.source.localeCompare(b.source));
    },{dailyTemplate,post});
    assert.deepEqual(complaintRows.map(row=>row.source),['https://example.org/a','https://example.org/b']);
    assert.equal(complaintRows[0].quote,complaintRows[1].quote);
    assert.match(complaintRows[0].metrics,/Рівень ризику — високий\. Реакції — 13\. Коментарі — ≥ 2/);
    assert.match(complaintRows[1].metrics,/Рівень ризику — низький\. Реакції — 24/);
    assert.doesNotMatch(complaintRows[1].metrics,/Коментарі — ≥ 2/);
    const rollingDaily=await page.evaluate(async({dailyTemplate,post})=>{
      const [{archiveReport},{fillReport},{publicSources}]=await Promise.all([
        import('/archive-report.mjs'),import('/reports.mjs'),import('/daily-sources.mjs')
      ]);
      const wire={...post,id:'wire',origin:'general',url:publicSources[4].url,published_at:publicSources[4].published_at,
        text:'У Запоріжжі рятувальники загасили три автомобілі.'};
      const fresh={...post,id:'fresh',published_at:'2026-12-11T13:00:00Z',
        text:'У Луцьку рятувальники загасили пожежу в будинку. Люди не постраждали.'};
      const fuel={...post,id:'fuel',origin:'general',url:'https://example.org/fuel',published_at:'2026-12-11T15:00:00Z',
        text:'Ціни на пальне зросли на 5 відсотків.'};
      const render=(items,now)=>{
        const snapshot={items},selection={period:'24h',platform:'all',region:'all',dsns:false};
        const report=archiveReport(snapshot,null,selection,new Date(now));
        const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
        const fields=selector=>[...doc.querySelectorAll(selector)].map(el=>el.textContent.trim()).join('\n');
        const labels='.doc-title,.doc-org,.sm-platforms thead th';
        const css=doc.querySelector('style').textContent,headings=fields(labels);
        fillReport(doc,'daily',report,snapshot,null);
        const links=[...doc.querySelectorAll('a[href]')].map(el=>el.href);
        const eventLinks=[...doc.querySelectorAll('p.post-card .post-footer a[href]')].map(el=>el.href);
        const names=[...doc.querySelectorAll('.speaker-details article.spk-card .spk-name')].map(el=>el.textContent.trim());
        return {count:report.statistics.posts,header:fields('.doc-date'),titles:fields('.post-title'),details:fields('.post-text'),
          names,eventLinks,heading:fields('h3.top5-label'),partners:fields('.partner-row-val'),technology:fields('.inno-title'),
          sources:[...doc.querySelectorAll('.speaker-details p')].map(p=>p.querySelector('a[href]')?.href),
          feedback:fields('.pn-card-text'),body:doc.body.textContent,links,
          stylesSame:css===doc.querySelector('style').textContent,headingsSame:headings===fields(labels)};
      };
      return {first:render([wire],'2026-12-10T21:35:00Z'),next:render([wire,fresh,fuel],'2026-12-11T21:35:00Z'),
        expectedEvents:publicSources.filter(s=>s.event).map(s=>s.url),expectedLinks:[2,3,5,9].map(i=>publicSources[i].url),priorLinks:publicSources.map(ref=>ref.url),freshUrl:fresh.url};
    },{dailyTemplate,post});
    {
      const {first,next,expectedEvents,expectedLinks,priorLinks,freshUrl}=rollingDaily;
      for(const day of [first,next]){
        assert(day.stylesSame && day.headingsSame,'Daily report must retain template styles and headings');
      }
      assert.equal(first.count,1);
      assert.equal(first.heading,'П’ять подій у висвітленні ДСНС');
      assert.match(first.header,/Усього публікацій1\b/);
      assert.match(first.titles,/торговельному центрі/iu);
      assert.match(first.details,/\b32\b/);
      assert.deepEqual(first.names.sort(),['Іван Вигівський','Ігор Чайка','Ірина Романюк','Сергій Данілін'].sort());
      assert.equal(first.sources.length,4);
      assert(first.sources.every(url=>priorLinks.includes(url)),'Each speaker paragraph cites a source in the selected window');
      assert.deepEqual(first.eventLinks.sort(),expectedEvents.sort());
      assert.match(first.partners,/FIAT Ducato/iu);
      assert.match(first.technology,/робот/iu);
      assert.match(first.feedback,/подяку/iu);
      for(const url of expectedLinks)assert(first.links.includes(url),'Missing daily source '+url);
      assert.equal(next.count,2);
      assert.equal(next.heading,'Події у висвітленні ДСНС');
      assert.match(next.header,/Усього публікацій2\b/);
      assert.match(next.header,/«Всі пости»1«ДСНС ресурси»1/);
      assert.match(next.titles,/Луцьку/);
      assert.match(next.details,/Люди не постраждали/);
      assert.doesNotMatch(next.body,/ціни на пальне|торговельному центрі|три автомобілі|Вигівський|FIAT Ducato|Пожежний робот|Ігор Чайка/iu);
      assert.deepEqual(next.eventLinks,[freshUrl]);
      assert(!next.links.some(url=>priorLinks.includes(url)));
    }
    const partnerFields=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const daily=new DOMParser().parseFromString(dailyTemplate,'text/html');
      const snapshot={items:[{...post,text:'Рятувальники Кам’янця отримали новий генератор від італійських партнерів'}]};
      const report=archiveReport(snapshot,null,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      fillReport(daily,'daily',report,snapshot,null);
      const field=selector=>daily.querySelector(selector).textContent.trim();
      return [field('.partner-donor-name'),daily.querySelector('.partner-card a[href]').href,
        ...[...daily.querySelectorAll('.partner-card .partner-row-val')].slice(0,2).map(el=>el.textContent.trim())];
    },{dailyTemplate,post});
    assert.deepEqual(partnerFields,['італійських партнерів',post.url,'новий генератор','Рятувальники Кам’янця']);
    const speakersCheck=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const now=new Date('2026-10-30T12:00:00Z');
      return ['Т.в.о.','В.о.'].map(prefix=>{
        const snapshot={items:[
          ...Array.from({length:5},(_,i)=>({...post,id:'regular'+i,text:'Речник ДСНС Петро Коваль підтвердив участь. Речник ДСНС Петро Коваль пояснив зміни.'})),
          {...post,id:'low',text:'Речниця ДСНС Олена Лисенко повідомила про навчання.'},
          {...post,id:'quote',title:'❗️',text:'❗️\n🔵 Рятувальники провели навчання. Голова ДСНС України Іван Коваль: «Усі учасники впоралися».'},
          {...post,id:'acting',text:prefix+' голови Національної поліції України Анна Кравчук закликала дослухатися до порад ДСНС.'},
          {...post,id:'deputy',text:'Заступниця міністра внутрішніх справ України Ірина Ткач поінформувала про роботу рятувальників.'}
        ]};
        const r=archiveReport(snapshot,null,{period:'24h',platform:'all',region:'all'},now);
        const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
        fillReport(doc,'daily',r,snapshot,null);
        const rows=[...doc.querySelectorAll('.speaker-details article.spk-card')];
        const details=doc.querySelectorAll('.speaker-details p');
        const speakers=Object.fromEntries(rows.map((row,i)=>[row.querySelector('.spk-name').textContent.trim(),{
          role:row.querySelector('.spk-pos').textContent.trim(),subject:details[i].querySelector('.spk-row-val').textContent.trim()}]));
        return speakers;
      });
    },{dailyTemplate,post});
    for(const [index,speakers] of speakersCheck.entries()){
      assert.deepEqual(Object.keys(speakers),['Іван Коваль','Ірина Ткач','Петро Коваль','Анна Кравчук']);
      assert.equal(speakers['Іван Коваль'].subject,'Рятувальники провели навчання.');
      assert.equal(speakers['Іван Коваль'].role,'Голова ДСНС');
      assert.match(speakers['Ірина Ткач'].role,/^Заступниця міністра/);
      assert.equal(speakers['Анна Кравчук'].role,(index?'В.о.':'Т.в.о.')+' голови НПУ');
    }
    const coverageCheck=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs');
      const {fillReport}=await import('/reports.mjs');
      const now=new Date('2026-10-30T12:00:00Z'), cases=[];
      const verified={...post,text:'У Львові рятувальники загасили пожежу. До гасіння залучили пожежного робота. Про це заявила речниця ДСНС України Анна Коваль.'};
      const supplies={...post,id:'delivery',origin:'general',platform:'facebook',text:'Партнери з Німеччини передали ДСНС два пожежні автомобілі.'};
      const film={...post,id:'video',origin:'general',platform:'youtube',text:'Державний секретар МВС Іван Петренко розповів про роботу ДСНС.',views:234};
      const analysis={assessments:{[post.id]:{status:'completed',version:'argus-dsns-v1',
        assessments:{relevance:{value:true},topic:{value:'innovation'},sentiment:{value:'negative'},critical:{value:true},risk:{value:'high'}}}}};
      for(const items of [[],[post],[verified,supplies,film]]){
        const snapshot={items}, scores=items.length===3?analysis:null;
        const r=archiveReport(snapshot,scores,{period:'24h',platform:'all',region:'all'},now);
        const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
        fillReport(doc,'daily',r,snapshot,scores);
        const walker=doc.createTreeWalker(doc.body,4),blank=[];
        while(walker.nextNode()){
          const value=walker.currentNode.textContent.trim(),parent=walker.currentNode.parentElement;
          if(!/^(?:—|Немає даних(?: за період)?|Не вказано)$/.test(value))continue;
          if(!parent.closest('[hidden], [style*="display: none"]'))blank.push([parent.tagName,parent.className,parent.parentElement.className,value]);
        }
        cases.push({posts:r.statistics.posts,blank});
      }
      return cases;
    },{dailyTemplate,post});
    assert.equal(coverageCheck.length,3);
    for(const item of coverageCheck)assert.deepEqual(item.blank,[],'daily '+item.posts+' posts');
    const statementCase=await page.evaluate(async({dailyTemplate,post})=>{
      const {archiveReport}=await import('/archive-report.mjs'),{fillReport}=await import('/reports.mjs');
      const current={...post,platform:'instagram',source_name:'ГУ ДСНС у Львівській області',
        text:'ДСНС нагадує жителям громади про зміни у графіку прийому громадян.'};
      const snapshot={items:[
        {...current,id:'old',origin:'general',url:'https://example.org/old',published_at:'2026-10-30T07:00:00Z'},
        {...current,id:'future',platform:'facebook',published_at:'2026-10-30T12:01:00Z'},
        {...current,id:'expired',platform:'x',published_at:'2026-10-29T11:59:00Z'},current]};
      const r=archiveReport(snapshot,null,{period:'24h',platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      const doc=new DOMParser().parseFromString(dailyTemplate,'text/html');
      fillReport(doc,'daily',r,snapshot,null);
      const field=selector=>doc.querySelector(selector)?.textContent.trim();
      return {rows:doc.querySelectorAll('.sm-platform-card').length,platform:field('.sm-platform-head'),
        count:field('.sm-total'),total:field('.sm-grand-total'),date:field('.latest-post'),
        link:doc.querySelector('.latest-post')?.href,source:doc.querySelector('.latest-post').title,heading:field('.speaker-heading'),
        speakerCount:doc.querySelectorAll('.spk-card').length,excerpt:field('.statement-text'),
        citation:doc.querySelector('.institution a')?.href,body:doc.body.textContent};
    },{dailyTemplate,post});
    assert.equal(statementCase.rows,1);
    assert.equal(statementCase.platform,'Instagram');
    assert.equal(statementCase.count,'2');
    assert.equal(statementCase.total,'2');
    assert.equal(statementCase.link,post.url);
    assert.match(statementCase.date,/30[.]10.*12:00/);
    assert.match(statementCase.source,/ГУ ДСНС у Львівській області/);
    assert.equal(statementCase.speakerCount,0);
    assert.equal(statementCase.heading,'Офіційні повідомлення підрозділів ДСНС');
    assert.match(statementCase.excerpt,/графіку прийому/);
    assert.equal(statementCase.citation,post.url);
    assert.doesNotMatch(statementCase.body,/не знайдено|Facebook|Виступів|≥ 0/iu);
    const frame=page.frameLocator('iframe');
    const width=Number(process.env.REPORT_VIEWPORT||1440);
    async function verifyLayout() {
      const child=frame.locator('main.page');
      const dimensions=await child.evaluate(async el=>{
        const doc=el.ownerDocument, view=doc.defaultView;
        const logo=el.querySelector('.doc-header .doc-logo');
        const art=el.querySelector('.doc-art');
        await Promise.all([logo.decode(),art.decode()]);
        const title=el.querySelector('.doc-header .doc-title'),subtitle=el.querySelector('.doc-header .doc-org');
        const titleStyle=view.getComputedStyle(title),postStyle=view.getComputedStyle(el.querySelector('p.post-card .post-text'));
        const rect=el.getBoundingClientRect();
        return {width:rect.width,viewport:doc.documentElement.clientWidth,scroll:doc.documentElement.scrollWidth,
          font:parseFloat(postStyle.fontSize),face:postStyle.fontFamily,logo:new URL(logo.src).pathname,
          titleColor:titleStyle.color,heading:title.innerText,logoWidth:logo.getBoundingClientRect().width,
          art:art.naturalWidth,
          headingBelow:title.getBoundingClientRect().top>=subtitle.getBoundingClientRect().bottom-1,
          body:doc.body.getBoundingClientRect().height, frame:view.innerHeight};
      });
      assert.equal(dimensions.logo,'/report-templates/dsns-emblem.svg');
      assert(dimensions.headingBelow&&dimensions.art>1000);
      assert.equal(dimensions.heading.replace(/\s+/g,' '),'Щоденна аналітична довідка');
      assert.equal(dimensions.titleColor,'rgb(6, 31, 71)');
      assert.match(dimensions.face,/Inter|Arial/i);
      assert(dimensions.scroll<=dimensions.viewport+1,JSON.stringify(dimensions));
      assert(await child.locator('table').evaluateAll(tables=>tables.every(t=>
        [...t.rows].every(row=>[...row.cells].reduce((sum,cell)=>sum+cell.colSpan,0)===6 &&
          [...row.cells].every(cell=>cell.scrollWidth<=cell.clientWidth+1)))));
      if(width<=800){
        assert(dimensions.width<=dimensions.viewport,JSON.stringify(dimensions));
        assert(dimensions.font>=13,JSON.stringify(dimensions));
        assert(dimensions.frame>=dimensions.body,JSON.stringify(dimensions));
        assert(await page.locator('body').evaluate(el=>el.scrollWidth<=document.documentElement.clientWidth+1));
        const targets=await page.getByRole('button').evaluateAll(controls=>controls.map(el=>el.getBoundingClientRect().height));
        assert(targets.every(value=>value>=44),JSON.stringify(targets));
      } else {
        assert(dimensions.width>794 && dimensions.width<=890,JSON.stringify(dimensions));
        assert(dimensions.logoWidth>=36 && dimensions.logoWidth<=54);
      }
      await page.emulateMedia({media:'print'});
      assert(await child.evaluate(el=>{
        const doc=el.ownerDocument,view=doc.defaultView;
        const sheets=[...el.querySelectorAll('section.sheet')];
        return doc.documentElement.scrollWidth<=doc.documentElement.clientWidth+1 &&
          sheets.length===3 && sheets.slice(1).every((sheet,i)=>
            view.getComputedStyle(sheet).breakBefore==='page' || view.getComputedStyle(sheets[i]).breakAfter==='page');
      }),'Print the three sections on separate sheets without horizontal overflow');
      await page.emulateMedia({media:'screen'});
    }
    const generate=page.getByRole('button',{name:'Згенерувати довідку'});
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await frame.locator('.doc-title').waitFor();
    assert.equal(await frame.locator('.media-mentions .card-val').textContent(),'—');
    assert.equal(await frame.locator('.post-text').first().textContent(),'—');
    const blankEdit=page.getByRole('button',{name:'Редагувати',exact:true});
    const approve=page.getByRole('button',{name:'Затвердити та завантажити',exact:true});
    const printAction=page.getByRole('button',{name:'Друк',exact:true});
    async function checkPrint(isPartial){
      const preview=page.locator('iframe');
      await preview.evaluate(el=>{
        delete el.dataset.printRequested;
        el.contentWindow.print=()=>{el.dataset.printRequested='yes';};
      });
      await printAction.click();
      assert.equal(await preview.getAttribute('data-print-requested'),'yes');
      assert.equal((await frame.locator('#report-edit-style').textContent()).includes('Часткова довідка'),isPartial);
    }
    async function reviewPartial(accept){
      const response=page.waitForEvent('dialog',{timeout:5000}).then(async dialog=>{
        const message=dialog.message();
        if(accept)await dialog.accept();else await dialog.dismiss();
        return message;
      });
      const [message]=await Promise.all([response,approve.click()]);
      assert.match(message,/Часткова довідка.*лише завантажені публікації/);
    }
    assert(await blankEdit.isVisible());assert(await approve.isVisible());
    assert(await approve.isDisabled());
    assert.equal(await page.locator('.report-generation-actions button[aria-pressed]').count(),0);
    assert.equal(await frame.locator('.spk-card').count(),4);
    assert.deepEqual(await frame.locator('.sheet h2.section-title').allTextContents(),
      ['Медійна присутність ДСНС','Технології та допомога партнерів','Платформи та тональність']);
    assert.deepEqual(await frame.locator('.sheet h3').allTextContents(),
      ['Теми дня','П’ять подій у висвітленні ДСНС','Ключові спікери','Рятувальні технології',
       'Допомога рятувальникам','Медіа та інформаційні ризики','Тон публікацій і ставлення до ДСНС','Репутаційні ризики та відгуки']);
    assert.equal(await frame.locator('.spk-card .spk-pos').count(),4);
    assert.deepEqual(await frame.locator('.sm-platforms thead th').allTextContents(),
      ['Платформа','Дописи','Останній допис','Взаємодії','Коментарі','Перегляди']);
    await blankEdit.click();
    await frame.locator('.post-text').first().fill('Власний текст до генерації');
    const manualDownload=page.waitForEvent('download');
    await approve.click();
    const manualFile=await manualDownload;
    const manual=JSON.parse(fs.readFileSync(await manualFile.path(),'utf8'));
    assert.equal(manual.report.origin,'manual');
    assert(manual.html.includes('Власний текст до генерації'));
    assert.deepEqual(manual.sources,[]);
    assert(manual.unresolved_fields.length>0);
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
    assert.equal(await frame.locator('.pn-empty .card-val').nth(1).textContent(),'100%');
    // Every platform supplied text. The twelve preliminary ratings are a
    // subset of those thirteen texts, independent of the one TypeSafe score.
    const generalTone=await frame.locator('.tone-note').textContent();
    assert.match(generalTone,/Попередніх оцінок — 12/);
    assert.doesNotMatch(generalTone,/Без тексту/);
    assert.match(await frame.locator('.tone-general .tone-caption').textContent(),/13 із 13/);
    const generalCounts=(await frame.locator('.tone-general .tone-count').allTextContents()).map(Number);
    assert.deepEqual(generalCounts,[0,11,2]);
    assert.deepEqual(await frame.locator('.tone-service .tone-count').allTextContents(),['0','0','1']);
    assert.equal(await frame.locator('.tone-service .tone-negative .tone-bar').evaluate(e=>e.style.width),'100%');
    assert.equal(await frame.locator('.top5-label').first().textContent(),'Події у висвітленні ДСНС');
    assert.match(await frame.locator('.inno-title').first().textContent(),/пожежного робота/);
    assert.equal(await frame.locator('table.sm-platforms tbody tr.sm-platform-card').count(),13);
    for(const label of ['RSS','YouTube','VK','OK','TikTok','Mail.ru','MAX','Сайти']){
      const row=frame.locator('.sm-platforms').getByText(label,{exact:true}).locator('xpath=ancestor::tr[1]');
      assert.equal(await row.locator('td.sm-platform-head').textContent(),label);
      assert.equal(await row.locator('td.sm-total').textContent(),'1');
      if(label!=='RSS')assert.match(await row.locator('td.sm-views').textContent(),/\b24\b/);
    }
    assert.equal(await frame.locator('.partner-donor-name').first().textContent(),'Фонд з TikTok');
    assert.match(await frame.locator('.civil-list li').first().textContent(),/паводке/);
    assert.equal(await frame.locator('.enemy-card').filter({hasText:'паводке'}).count(),0);
    assert.match(await frame.locator('.prop-text').first().textContent(),/спростовуємо фейк/);
    assert.equal(await frame.locator('.tone-ring').innerText(),'13');
    assert.equal(await frame.locator('.cover .stat').count(),4);
    assert.equal(await frame.locator('.sm-platform-card .sm-comments').first().textContent(),'н/д');
    assert.equal(await frame.locator('.topic-list li').count()>0,true);
    await verifyLayout();
    await checkPrint(false);
    const edit=page.getByRole('button',{name:'Редагувати',exact:true});
    await edit.click();
    assert.equal(await frame.locator('.tone-plot [contenteditable]').count(),0);
    await frame.locator('.tone-note').fill('Відредагований висновок щодо тону');
    await frame.locator('.post-text').first().fill('Перевірений текст редактора');
    await page.getByRole('button',{name:'Завершити редагування'}).click();
    const downloadPromise=page.waitForEvent('download');
    await page.getByRole('button',{name:'Затвердити та завантажити'}).click();
    const download=await downloadPromise;
    assert.equal(download.suggestedFilename(),'argus-report-reviewed.json');
    const artifact=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(artifact.coverage,undefined);
    assert.equal(artifact.snapshot_sha256,'b'.repeat(64));assert.equal(artifact.sources[0].id,post.id);
    assert.equal(artifact.report.statistics.negative_percent,100);assert.equal(artifact.report.statistics.posts,13);
    assert.equal(artifact.report.statistics.media_articles,1);
    assert.equal(artifact.report.statistics.media_mentions_lower_bound,0);
    const textTone=artifact.report.statistics.post_tone;
    assert.equal(textTone.estimated,12);assert.equal(textTone.unclassified,0);
    assert.deepEqual(generalCounts,[textTone.positive,textTone.neutral,textTone.negative]);
    assert.equal(artifact.status,'approved');assert(artifact.html.includes('Перевірений текст редактора'));assert.deepEqual(artifact.unresolved_fields,[]);
    assert.equal(artifact.sources.length,13);
    assert(artifact.html.includes('Відредагований висновок щодо тону'));
    assert(artifact.html.includes('tone-plot tone-general')&&artifact.html.includes('tone-plot tone-service'));
    assert(artifact.html.includes('width: 100%'));
    if(process.env.REPORT_SCREENSHOT)await page.screenshot({path:process.env.REPORT_SCREENSHOT,fullPage:true});
    assert.equal(artifact.report.filters.period,'24h');
    assert.equal(artifact.report.filters.end-artifact.report.filters.start,86400);
    assert.match(await frame.locator('.doc-date').textContent(),/Усього публікацій13/);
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

    // First visit, no full archive: the verified feed still fills the daily report.
    await page.evaluate(async({post})=>{
      reports.clear();
      const main=document.getElementById('main'); main.replaceChildren();
      const m=await import('/reports.mjs');
      const timeout=()=>Promise.reject(new Error('Drive timeout'));
      window.reportScoreReads=0;
      const time=new Date(Date.now()-60000).toISOString();
      const original={...post,platform:'telegram',published_at:time,text:'ДСНС отримала гуманітарну допомогу. Про це повідомила речниця ДСНС Анна Коваль. Рятувальники випробували датчики диму.\nДонор: Благодійний фонд\nПередано: Генератор\nПроблема: Перебої живлення'};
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
    assert.match(await frame.locator('.post-title').first().textContent(),/ДСНС отримала гуманітарну допомогу/);
    assert.equal(await frame.locator('.spk-name').first().textContent(),'Анна Коваль');
    assert.equal(await frame.locator('.partner-donor-name').first().textContent(),'Благодійний фонд');
    assert.equal(await frame.locator('.partner-row-val').first().textContent(),'Генератор');
    assert((await frame.locator('.inno-row-content').nth(1).textContent()).includes('Перебої живлення'));
    assert((await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent()).includes('Очищений уривок'));
    assert.equal(await frame.locator('.sm-total').first().textContent(),'≥ 1');
    assert.equal(await page.evaluate(()=>window.reportScoreReads),1);
    assert(await approve.isEnabled());
    const periods=await frame.locator('.doc-date').allTextContents();
    assert(periods.length>0 && periods.every(label=>label.includes('За завантаженими')));
    assert(await page.getByRole('button',{name:'Редагувати',exact:true}).isEnabled());

    // Complete a partial preview at the original 24-hour cutoff.
    const header=frame.locator('.doc-date');
    const periodLine=()=>header.locator('.period').textContent();
    const partialLine=' · За завантаженими публікаціями';
    const waitForPartial=()=>frame.locator('.cover').filter({hasText:partialLine.trim()}).filter({hasText:/Усього публікацій1\b/}).waitFor();
    const waitForComplete=()=>frame.locator('.cover').filter({hasNotText:partialLine.trim()}).filter({hasText:/Усього публікацій2\b/}).waitFor();
    await page.evaluate(async({post})=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const m=await import('/reports.mjs');
      const row=(id,platform,age)=>({...post,id,platform,published_at:new Date(Date.now()-age).toISOString()});
      const recent=row('recent','vk',60000),older=row('older','facebook',12*3600000);
      window.archiveReads=0;
      window.reports=m.createReportsController(m.workspaceReportInputs({
        readArchive:()=>{window.archiveReads++;return new Promise(resolve=>{
          window.completeArchive=()=>resolve({items:[recent,older,row('expired','facebook',25*3600000)],snapshot_sha256:'a'.repeat(64)});
        });},
        readRecentFeed:async()=>({items:[recent]}),readAnalysis:async()=>null
      },()=>{throw Error("unexpected logout");}));
      reports.update({items:[]},null);reports.mount(main);
    },{post});
    await generate.click();
    await page.getByRole('status').filter({hasText:'Часткова довідка'}).waitFor();
    await waitForPartial();
    const archiveBar=page.getByRole('progressbar',{name:'Перебіг перевірки архіву'});
    await page.evaluate(()=>reports.progress({started:Date.now(),initial:true,verified:40,total:75}));
    await archiveBar.waitFor();
    assert.equal(await archiveBar.getAttribute('value'),'40');
    assert.match(await page.locator('.report-archive-progress').textContent(),/Перевірено змін.*40 \/ 75/);
    await page.evaluate(()=>reports.progress(null));
    assert(await page.locator('.report-archive-progress').isHidden());
    await waitForPartial();
    await checkPrint(true);
    await reviewPartial(false);
    assert(await approve.isEnabled());
    await page.evaluate(()=>window.completeArchive());
    await waitForComplete();
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    await frame.locator('.sm-platform-card').filter({hasText:'VK'}).locator('.sm-total').filter({hasText:/^1$/}).waitFor();
    assert.equal(await page.evaluate(()=>window.archiveReads),1);

    // Approving an interim preview keeps exactly that version, even when
    // the in-flight read resolves after approval.
    await generate.click();
    await waitForPartial();
    const interimDownload=page.waitForEvent('download');
    await reviewPartial(true);
    const interimArtifact=JSON.parse(fs.readFileSync(await (await interimDownload).path(),'utf8'));
    assert.equal(interimArtifact.report.statistics.posts,1);
    assert.equal(interimArtifact.report.coverage,'partial');
    await page.evaluate(()=>window.completeArchive());
    await generate.waitFor();
    await waitForPartial();
    assert.match(await page.getByRole('status').textContent(),/Часткову довідку затверджено/);

    // Drive the real report loader without waiting 45 seconds for its timeout.
    // Only intercept the two timers it schedules synchronously on entry.
    async function pendingReplay(timeout){
      await page.evaluate(async post=>{
        reports.clear();const main=document.getElementById('main');main.replaceChildren();
        const m=await import('/reports.mjs');
        const state=window.replayTest={reads:0,previews:0,scores:0};
        const head={last:41,sha:'a'.repeat(64)};
        const row=(id,origin,published_at)=>({...post,id,origin,published_at});
        const first=row('first','general','2025-01-01T21:45:12Z');
        state.full={liveSequence:head.last,live_sha256:head.sha,items:[
          first,row('last','dsns','2025-01-02T21:45:12Z'),
          row('expired','general','2025-01-01T21:45:11Z'),row('later','dsns','2025-01-02T21:45:13Z')]};
        const read=m.workspaceReportInputs({
          readArchive:()=>{state.reads++;return new Promise(resolve=>{state.release=resolve;});},
          readRecentFeed:async()=>{state.previews++;return {items:[first],head};},
          readAnalysis:async()=>{state.scores++;return null;},
        },()=>{throw Error('unexpected sign-out');});
        window.reports=m.createReportsController((...args)=>{
          const native=window.setTimeout;
          window.setTimeout=(fn,ms,...rest)=>{
            if(ms===1200){state.preview=fn;return 0;}
            if(ms===45000){state.expire=fn;return 0;}
            return native(fn,ms,...rest);
          };
          try{
            state.done=read(...args).then(inputs=>{
              const complete=inputs.completeArchive;
              if(complete)inputs.completeArchive=()=>state.done=complete();
              return inputs;
            });
            return state.done;
          }finally{window.setTimeout=native;}
        });
        reports.update({items:[]},null);reports.mount(main);
      },post);
      await page.locator('.report-period input').fill('2025-01-02T23:45:12');
      await generate.click();
      await page.evaluate(()=>replayTest.preview());
      await waitForPartial();
      if(timeout){
        await page.evaluate(()=>replayTest.expire());
        await generate.waitFor();
        await waitForPartial();
      }
      return periodLine();
    }
    const leaveReport=()=>page.evaluate(()=>document.getElementById('main').replaceChildren());
    const returnToReport=()=>page.evaluate(()=>reports.mount(document.getElementById('main')));
    const finishReplay=(patch={})=>page.evaluate(async patch=>{
      replayTest.release({...replayTest.full,...patch});
      await Promise.allSettled([replayTest.done]);
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    },patch);
    const reads=()=>page.evaluate(()=>[replayTest.reads,replayTest.previews,replayTest.scores]);
    const showPages=()=>page.evaluate(()=>{
      const {live_sha256:sha,liveSequence:last,items}=replayTest.full;
      reports.progress({started:Date.now(),initial:true,verified:20,total:41,
        preview:{sha,last,*rows(){yield* items;}}});
    });
    const growingPeriod=await pendingReplay(true);
    await showPages();
    await frame.locator('.cover').filter({hasText:partialLine.trim()}).filter({hasText:/Усього публікацій2\b/}).waitFor();
    assert.equal(await periodLine(),growingPeriod);
    assert.deepEqual(await reads(),[1,1,1]);
    await finishReplay();
    await waitForComplete();
    assert.equal(await periodLine(),growingPeriod.replace(partialLine,''));
    // A feed can advance after the long archive read starts. Show the
    // larger, isolated preview but only let the newer exact head finish.
    await pendingReplay(true);
    await page.evaluate(()=>{
      const {items}=replayTest.full;
      reports.progress({started:Date.now(),initial:true,verified:20,total:40,
        preview:{sha:'b'.repeat(64),last:40,baseRows:()=>[],*rows(){
          yield* items;
          yield {...items[0],id:'discovery',text:'ДСНС ліквідувала пожежу.',published_at:null,
            discovered_at:'2025-01-02T12:00:00Z'};
        }}});
    });
    const waitForLarger=()=>frame.locator('.cover').filter({hasText:partialLine.trim()}).filter({hasText:/Усього публікацій2\b/}).waitFor();
    await waitForLarger();
    const undated=await frame.locator('.undated-discoveries').innerText();
    assert.match(undated,/виявлено щонайменше 1/);
    assert.match(undated,/Зовнішніх згадок ДСНС — 1, з них у ЗМІ — 1/);
    assert.match(undated,/Пожежі — 1/);
    await finishReplay({liveSequence:40,live_sha256:'b'.repeat(64)});
    await waitForLarger();
    await page.evaluate(()=>reports.update({...replayTest.full,live_sha256:'c'.repeat(64)},null,{completeAt:Date.now()}));
    await waitForLarger();
    await page.evaluate(()=>reports.update(replayTest.full,null,{completeAt:Date.now()}));
    await waitForComplete();
    assert.equal(await frame.locator('.undated-discoveries').count(),0);
    assert.equal((await reads())[0],1);
    // No workspace update. Complete either while a different route is open
    // or after remounting, both mid-read and after the preview deadline.
    for(const [timeout,detached] of [[false,false],[true,false],[true,true]]){
      const period=await pendingReplay(timeout);
      await leaveReport();
      if(!detached){await returnToReport();await waitForPartial();}
      await finishReplay();
      if(detached)await returnToReport();
      await waitForComplete();
      assert.equal(await periodLine(),period.replace(partialLine,''));
      assert.deepEqual(await frame.locator('.totals .card-val').allTextContents(),['2','1','1']);
      assert.deepEqual(await reads(),[1,1,2]);
    }
    await pendingReplay(true);
    await leaveReport();await returnToReport();await waitForPartial();
    await edit.click();
    const manualTitle=frame.locator('.doc-title');
    await manualTitle.fill('Ручна правка після повернення');
    await showPages();
    await waitForPartial();
    await finishReplay();
    await waitForPartial();
    assert.equal(await manualTitle.textContent(),'Ручна правка після повернення');
    assert.equal((await reads())[0],1);

    // A slow replay may finish behind the newer preview or on another fork.
    // Only a coherent, fresh workspace read can complete either draft.
    for(const patch of [{liveSequence:40},{live_sha256:'b'.repeat(64)}]){
      const period=await pendingReplay(true);
      await finishReplay(patch);
      await waitForPartial();
      await page.evaluate(()=>reports.update(replayTest.full,null,{completeAt:Date.now()-3600000}));
      await waitForPartial();
      await page.evaluate(()=>reports.update(replayTest.full,null,{completeAt:Date.now()}));
      await waitForComplete();
      assert.equal(await periodLine(),period.replace(partialLine,''));
      assert.equal((await reads())[0],1);
    }
    console.log('PASS: one archive replay survives navigation, preserving the Kyiv cutoff, edits and verified journal head');

    // A later workspace refresh must rescue an untouched partial draft after
    // its original replay failed, without mistaking a compact base for full data.
    await page.evaluate(async({post})=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const {createReportsController}=await import('/reports.mjs');
      const now=Date.now(),row=(id,age)=>({...post,id,published_at:new Date(now-age).toISOString()});
      const recent=row('recovered-recent',60000),older=row('recovered-older',12*3600000);
      window.recoveredArchive={items:[recent,older,row('expired',25*3600000),row('after-cutoff',-60000)]};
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
    await waitForPartial();
    const originalPeriod=await periodLine();
    const originalHeader=await header.textContent();
    await page.evaluate(()=>reports.update(window.recoveredArchive,null));
    assert.equal(await header.textContent(),originalHeader);
    await page.evaluate(()=>reports.update(window.recoveredArchive,null,{completeAt:Date.now()-3600000}));
    assert.equal(await header.textContent(),originalHeader);
    await page.evaluate(()=>reports.update({...window.recoveredArchive,live_degraded:'page_read_http_408'},null,{completeAt:Date.now()}));
    assert.equal(await header.textContent(),originalHeader);
    // An older cached analysis timestamp must not strand the larger verified archive.
    await page.evaluate(()=>reports.update(window.recoveredArchive,window.recoveredStaleAnalysis,{completeAt:Date.now()}));
    await waitForComplete();
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    assert.equal(await periodLine(),originalPeriod.replace(partialLine,''));
    await page.evaluate(()=>reports.update(window.recoveredArchive,window.recoveredAnalysis,{completeAt:Date.now()}));
    await frame.locator('.tone-service .tone-positive .tone-count').filter({hasText:'1'}).waitFor();
    assert.equal(await page.evaluate(()=>window.recoveryReads),1);
    await waitForComplete();
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    const editedMetric=frame.locator('.pn-empty .card-val').first();
    await editedMetric.fill('Ручне значення');
    await page.evaluate(()=>reports.update({...window.recoveredArchive,items:[]},null,{completeAt:Date.now()}));
    assert.equal(await editedMetric.textContent(),'Ручне значення');

    // Leaving the report must not strand an untouched partial draft. Completion
    // while another tab is open keeps the original daily cutoff.
    async function navigationDraft(){
      await page.evaluate(async({post})=>{
        reports.clear();const main=document.getElementById('main');main.replaceChildren();
        const {createReportsController}=await import('/reports.mjs');
        const now=Date.now(),row=(id,age)=>({...post,id,published_at:new Date(now-age).toISOString()});
        const recent=row('navigation-recent',60000);
        window.navigationArchive={items:[recent,row('navigation-older',12*3600000),row('navigation-expired',25*3600000),row('navigation-future',-60000)]};
        window.navigationReads=0;
        window.reports=createReportsController(async(_current,_refresh,_preview,_signal,cutoff)=>{
          window.navigationReads++;window.navigationCutoff=cutoff.toISOString();
          return {snapshot:{items:[recent],partial:true},analysis:null,warning:'Partial navigation fixture'};
        });
        reports.update({items:[]},null);reports.mount(main);
      },{post});
      await generate.click();
      await page.getByRole('status').filter({hasText:'Partial navigation fixture'}).waitFor();
      await waitForPartial();
    }
    async function leaveCompleteReturn(){
      await page.evaluate(()=>{
        const main=document.getElementById('main');main.replaceChildren();
        reports.update(window.navigationArchive,null,{completeAt:Date.now()});
        reports.mount(main);
      });
    }
    await navigationDraft();
    const navigationPeriod=await periodLine();
    await leaveCompleteReturn();
    await waitForComplete();
    assert.equal(await periodLine(),navigationPeriod.replace(partialLine,''));
    assert.equal(await page.locator('.report-summary-box').textContent(),'');
    assert.equal(await page.evaluate(()=>window.navigationReads),1);
    const completedExport=page.waitForEvent('download');
    await page.getByRole('button',{name:'Затвердити та завантажити'}).click();
    const completedDownload=await completedExport;
    const completedArtifact=JSON.parse(fs.readFileSync(await completedDownload.path(),'utf8'));
    assert.equal(completedArtifact.report.generated_at,await page.evaluate(()=>window.navigationCutoff));
    assert.equal(completedArtifact.report.statistics.posts,2);
    assert.equal(completedArtifact.report.filters.period,'24h');
    assert.equal(completedArtifact.report.filters.end-completedArtifact.report.filters.start,86400);

    // Cancellation keeps edits. Approval keeps coverage on screen, on paper
    // and in the downloaded file, even after leaving the reports view.
    await navigationDraft();
    assert(await approve.isEnabled());
    await checkPrint(true);
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    assert.equal(await frame.locator('.period[contenteditable],.edition[contenteditable]').count(),0);
    await frame.locator('.pn-empty .card-val').first().fill('Збережене ручне значення');
    await reviewPartial(false);
    assert(await page.getByRole('button',{name:'Завершити редагування'}).isEnabled());
    assert(await approve.isEnabled());
    await leaveCompleteReturn();
    await frame.locator('.pn-empty .card-val').first().filter({hasText:'Збережене ручне значення'}).waitFor();
    assert.equal(await page.evaluate(()=>window.navigationReads),1);
    assert(await approve.isEnabled());
    await checkPrint(true);
    const savePartial=page.waitForEvent('download');
    await reviewPartial(true);
    const partialFile=await savePartial;
    assert.equal(partialFile.suggestedFilename(),'argus-report-reviewed-partial.json');
    const part=JSON.parse(fs.readFileSync(await partialFile.path(),'utf8'));
    assert.equal(part.status,'approved');
    assert.equal(part.coverage,'partial');
    assert.equal(part.report.coverage,'partial');
    assert.match(part.coverage_note,/Часткова довідка/);
    assert.match(part.html,/За завантаженими публікаціями/);
    assert.match(part.html,/Збережене ручне значення/);
    await leaveCompleteReturn();
    await waitForPartial();
    const secondSave=page.waitForEvent('download');
    await page.getByRole('button',{name:'Завантажити затверджену довідку'}).click();
    const copy=JSON.parse(fs.readFileSync(await (await secondSave).path(),'utf8'));
    assert.equal(copy.approved_at,part.approved_at);
    assert.equal(copy.report.coverage,'partial');
    await edit.click();
    await reviewPartial(false);
    assert(await approve.isEnabled());

    // No publications in the selected window means there is no document to export.
    await page.evaluate(async()=>{
      reports.clear();const main=document.getElementById('main');main.replaceChildren();
      const {createReportsController}=await import('/reports.mjs');
      window.reports=createReportsController(async()=>({snapshot:{items:[]},analysis:null}));
      reports.update({items:[]},null);reports.mount(main);
    });
    await generate.click();
    await page.getByRole('status').filter({hasText:'немає публікацій'}).waitFor();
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
        window.scoreArchive={items:[row('score-today',60000),row('score-expired',25*3600000),
          row('score-old',8*86400000),row('score-future',-60000)]};
        const score=tone=>({status:'completed',version:'argus-dsns-v1',
          assessments:{sentiment:{value:tone},topic:{value:'rescue'}}});
        window.outsideAnalysis={assessments:{'score-old':score('negative'),'score-future':score('negative')}};
        window.arrivingAnalysis={updated_at:new Date(now).toISOString(),assessments:{...window.outsideAnalysis.assessments,
          'score-today':score('positive'),'score-expired':score('negative')}};
        window.staleAnalysis={updated_at:new Date(now-3600000).toISOString(),assessments:{'score-today':score('negative')}};
        window.completeScoreReads=0;
        window.reports=createReportsController(async(_current,_refresh,_preview,_signal,cutoff)=>{
          window.completeScoreReads++;window.completeScoreCutoff=cutoff.toISOString();
          return {snapshot:window.scoreArchive,analysis:null};
        });
        reports.update(window.scoreArchive,null,{completeAt:Date.now()});reports.mount(main);
      },{post});
      await generate.click();
      await frame.locator('.pn-empty .card-val').first().filter({hasText:'Без оцінки'}).waitFor({state:'attached'});
      assert(await frame.locator('.pn-empty').isHidden());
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
    await frame.locator('.media-mentions .card-val').filter({hasText:/^ЗМІ не визначено$/}).waitFor();
    const sourcePeriod=await frame.locator('.doc-date').textContent();
    await page.evaluate(()=>{
      window.registered=[{platform:'instagram',id:'outlet',category:'ЗМІ'}];
      reports.update(window.sourceArchive,null);
    });
    await frame.locator('.media-mentions .card-val').filter({hasText:/^1$/}).waitFor();
    assert.equal(await frame.locator('.doc-date').textContent(),sourcePeriod);
    await page.evaluate(()=>{
      const main=document.getElementById('main');main.replaceChildren();
      window.registered=[];reports.update(window.sourceArchive,null);reports.mount(main);
    });
    await frame.locator('.media-mentions .card-val').filter({hasText:/^ЗМІ не визначено$/}).waitFor();
    assert.equal(await page.evaluate(()=>window.registryReads),1);
    await completedScoreDraft();
    const scorePeriod=await frame.locator('.doc-date').textContent();
    const toneCoverage=frame.locator('.tone-coverage');
    assert.match(await toneCoverage.textContent(),/немає підтверджених оцінок TypeSafe.*Кількість публікацій — 1\./);
    await page.evaluate(()=>reports.update(window.scoreArchive,window.outsideAnalysis,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.pn-empty .card-val').first().textContent(),'Без оцінки');
    // A fresh score on the same complete archive can follow a pre-click archive read.
    await page.evaluate(()=>reports.update(window.scoreArchive,window.arrivingAnalysis,{completeAt:Date.now()-3600000}));
    await frame.locator('.tone-service .tone-positive .tone-count').filter({hasText:'1'}).waitFor();
    assert.equal(await frame.locator('.pn-empty .card-val').nth(1).textContent(),'0%');
    assert.equal(await frame.locator('.doc-date').textContent(),scorePeriod);
    assert.match(await toneCoverage.textContent(),/ставлення до ДСНС позитивне/);
    assert.match(await frame.locator('.tone-service .tone-caption').textContent(),/1 із 1 перевірених/);
    assert.doesNotMatch(await toneCoverage.textContent(),/Без визначеної тональності — 1/);
    assert((await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent()).includes('score-today'));
    await page.evaluate(()=>reports.update({...window.scoreArchive},window.staleAnalysis,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.pn-empty .card-val').first().textContent(),'100%');
    assert.match(await header.textContent(),/Усього публікацій1\b/);
    assert.equal(await page.evaluate(()=>window.completeScoreReads),1);

    for(const protectedState of ['untouched','edited','approved']){
      await completedScoreDraft();
      const beforePeriod=await periodLine();
      const scoreMetric=frame.locator('.pn-empty .card-val').first();
      if(protectedState==='edited'){
        await page.getByRole('button',{name:'Редагувати',exact:true}).click();
        await scoreMetric.fill('Ручна оцінка');
      }else if(protectedState==='approved'){
        const approval=page.waitForEvent('download');
        await page.getByRole('button',{name:'Затвердити та завантажити'}).click();await approval;
      }
      await page.evaluate(()=>{
        const main=document.getElementById('main');main.replaceChildren();
        reports.update(window.scoreArchive,window.arrivingAnalysis,{completeAt:Date.now()});
        reports.mount(main);
      });
      await scoreMetric.filter({hasText:protectedState==='untouched'?'100%':protectedState==='edited'?'Ручна оцінка':'Без оцінки'}).waitFor({state:'attached'});
      assert.equal(await scoreMetric.isVisible(),protectedState==='edited');
      assert.equal(await frame.locator('.tone-service').count(),protectedState==='untouched'?1:0);
      assert.equal(await periodLine(),beforePeriod);
      assert.equal(await page.evaluate(()=>window.completeScoreReads),1);
      if(protectedState==='approved')assert(await page.getByRole('button',{name:'Завантажити затверджену довідку'}).isEnabled());
    }
    console.log('PASS: newly verified scores fill untouched complete reports at the original cutoff; outside-period scores, edits and approvals stay protected without extra archive reads');

    // Late publications can fill completed reports without new model scores.
    // The original cutoff survives both background and route changes.
    await completedScoreDraft();
    const frozen=await periodLine();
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
    assert.equal(await periodLine(),frozen);
    assert.match(await toneCoverage.textContent(),/немає підтверджених оцінок TypeSafe.*Кількість публікацій — 5\./);
    assert.match(await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent(),/подякували рятувальникам ДСНС/);
    assert.match(await frame.locator('.pn-col').last().locator('.pn-card-title').first().textContent(),/позиція автора/);
    assert.match(await frame.locator('.crisis-quote').first().textContent(),/подали скаргу/);
    assert.match(await frame.locator('.inno-row-content').nth(1).textContent(),/Попередження про небезпечні погодні явища/);
    assert.doesNotMatch(await frame.locator('body').textContent(),/Петро Коваль|надіслала запити/);
    await page.evaluate(()=>{
      const main=document.getElementById('main');main.replaceChildren();
      const rows=Array.from({length:5},(_,i)=>({...lateArchive.items[0],id:'brief'+i,reach:100+i,
        text:'Заступниця міністра внутрішніх справ Олена Коваль поінформувала про роботу ДСНС на місці події '+i+'.'}));
      const snapshot={items:[...lateArchive.items,...rows]};
      const scores={assessments:{brief0:{status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value:'positive'}}}}};
      reports.update(snapshot,scores,{completeAt:Date.now()});reports.mount(main);
    });
    await toneCoverage.filter({hasText:/Без перевірки TypeSafe — 9/}).waitFor({timeout:5000});
    assert.equal(await periodLine(),frozen);
    const deputy=frame.locator('.spk-card').filter({hasText:'Олена Коваль'}).first();
    assert.match(await deputy.locator('.spk-count').textContent(),/\b5\b/);
    assert.equal(await frame.locator('.reach .card-val').textContent(),'≥ 104');
    assert.match(await frame.locator('.pn-col').first().locator('.pn-card-text').first().textContent(),/місці події 0/);
    assert.equal(await page.evaluate(()=>window.completeScoreReads),1);
    await page.getByRole('button',{name:'Редагувати',exact:true}).click();
    await frame.locator('.reach .card-val').fill('Перевірено');
    await page.evaluate(()=>reports.update(lateArchive,null,{completeAt:Date.now()}));
    assert.equal(await frame.locator('.reach .card-val').textContent(),'Перевірено');
    console.log('PASS: daily report refreshes late in-period evidence, preserves reviewed edits and includes untagged scores');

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
    assert.equal(await frame.locator('.media-mentions .card-val').textContent(),'—');
    assert.equal(await frame.locator('.post-text').first().textContent(),'—');
    await page.evaluate(()=>{reports.clear();document.getElementById('main').replaceChildren();reports.mount(document.getElementById('main'));});
    assert(await page.getByText('Увійдіть, щоб відкрити архів.').isVisible());
    assert.equal(external,0);assert.deepEqual(errors,[]);
    assert.deepEqual([...requestedTemplates],['report-templates/daily.html']);
    console.log(JSON.stringify({daily:result,preview:true,editing:true,approvalExport:true,logoutClears:true,externalRequests:external}));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
