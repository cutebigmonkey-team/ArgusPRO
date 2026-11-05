// Browser integration test. Install playwright in the test environment; no live data.
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const templates=Object.fromEntries(['daily','zvit'].map(n=>[n,fs.readFileSync(path.join(root,'frontend/web/report-templates',n+'.html'),'utf8')]));
const csp=fs.readFileSync(path.join(root,'frontend/cloud/workspace.html'),'utf8').match(/<meta http-equiv="Content-Security-Policy"[^>]+>/i)[0];
const post={id:'test:1',platform:'rss',source_name:'Тестове джерело',url:'https://example.org/source',text:'SYNTHETIC <img src=x onerror=alert(1)> publication',published_at:'2026-10-30T10:00:00Z',files:[]};
const report={filters:{period:'7d',platform:'all',region:'all',dsns:false,start:1792756800,end:1793361600},
  statistics:{posts:1,assessed:1,sources:1,positive:0,neutral:0,negative:1,sentiment_classified:1,positive_neutral_percent:0,negative_percent:100,critical:1,complaints:1,resonance:0,engagement:null},
  evidence:{positive:[],negative:['test:1'],critical:['test:1'],complaints:['test:1'],resonance:[],innovation:[],partners:[]},
  topics:[{topic:'fire',count:1,post_id:'test:1'}],platforms:[{platform:'rss',posts:1}],generated_at:'2026-10-30T12:00:00Z',status:'draft',note:'Synthetic test only'};
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{})});
  try {
    const context=await browser.newContext({viewport:{width:1440,height:1000},acceptDownloads:true});
    let external=0;const errors=[];
    await context.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='argus-test.invalid'){external++;return route.abort();}
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="utf-8">'+csp+'<link rel="stylesheet" href="/styles.css"><main id="main"></main>'});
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
          fakeSentiment:source.querySelector('.sent-pos')?.style.width,unknown:source.body.textContent.includes('—*'),
          injectedImages:source.querySelectorAll('img[src="x"]').length});
      }
      const latest={items:[{...post,published_at:new Date(Date.now()-60000).toISOString()}],snapshot_sha256:'b'.repeat(64)};
      window.reportReads=0;
      window.reports=m.createReportsController(async()=>{window.reportReads++;return {snapshot:latest,analysis:null};});
      reports.update({items:[]},null);
      reports.mount(document.getElementById('main'));
      return result;
    },{templates,post,report});
    for(const r of results){assert(r.headingsSame,r.template+' headings');assert(r.structureSame,r.template+' structure');assert(r.stylesSame,r.template+' CSS');assert(!r.fakeNames);assert(!r.fakeNumbers);assert(r.unknown);assert.equal(r.injectedImages,0);if(r.template==='daily')assert.equal(r.fakeSentiment,'0%');}
    const frame=page.frameLocator('iframe');
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await frame.locator('.doc-title').waitFor();
    assert.equal(await frame.locator('.post-text').first().textContent(),'—*');
    assert(await page.getByRole('button',{name:'Затвердити та завантажити'}).isDisabled());
    const edit=page.getByRole('button',{name:'Редагувати',exact:true});
    await edit.click();
    await frame.locator('.doc-title').first().fill('Робочий заголовок');
    await frame.locator('table th').first().fill('Редагована колонка');
    await frame.locator('tbody tr').last().locator('td [contenteditable="plaintext-only"],td[contenteditable="plaintext-only"]').last().fill('Останній рядок');
    await frame.locator('.card-val').first().fill('Внесено редактором');
    await page.getByRole('button',{name:'Завершити редагування'}).click();
    assert.equal(await page.evaluate(()=>window.reportReads),0);
    await page.getByRole('button',{name:'Згенерувати довідку'}).click();
    await frame.getByText(/SYNTHETIC/).first().waitFor();
    assert(await page.locator('.report-summary-box').isHidden());
    assert.equal(await frame.locator('.card-val').first().textContent(),'Внесено редактором');
    assert.equal(await frame.locator('.doc-title').first().textContent(),'Робочий заголовок');
    assert.equal(await frame.locator('table th').first().textContent(),'Редагована колонка');
    assert.equal(await page.evaluate(()=>window.reportReads),1);
    assert((await frame.locator('.top5-label').first().textContent()).includes('Останні публікації'));
    assert((await frame.locator('.post-text').first().textContent()).includes('SYNTHETIC'));
    await edit.click();
    await frame.locator('.post-text').first().fill('Перевірений текст редактора');
    await page.getByRole('button',{name:'Завершити редагування'}).click();
    assert.equal(await frame.locator('.post-text').first().textContent(),'Перевірений текст редактора');
    const downloadPromise=page.waitForEvent('download');
    await page.getByRole('button',{name:'Затвердити та завантажити'}).click();
    const download=await downloadPromise;
    const artifact=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
    assert.equal(artifact.snapshot_sha256,'b'.repeat(64));assert.equal(artifact.sources[0].id,post.id);
    assert.equal(artifact.report.statistics.negative_percent,null);
    assert.equal(artifact.status,'approved');assert(artifact.html.includes('Перевірений текст редактора'));assert(artifact.unresolved_fields.length>0);
    assert(artifact.html.includes('Останній рядок'));
    assert(await page.getByRole('button',{name:'Затвердити та завантажити'}).isDisabled());
    if(process.env.REPORT_SCREENSHOT)await page.screenshot({path:process.env.REPORT_SCREENSHOT,fullPage:true});
    const selects=page.locator('select');await selects.nth(0).selectOption('zvit');
    await frame.locator('.ph-title').first().waitFor();assert.equal((await frame.locator('.m-val').nth(1).textContent()).trim(),'—*');
    await page.getByRole('button',{name:'Згенерувати довідку'}).click();
    await frame.locator('.m-val').nth(1).filter({hasText:'1'}).waitFor();
    await edit.click();
    await frame.locator('.ph-title').last().fill('Редагована сторінка');
    await frame.locator('tbody tr').first().locator('td').first().fill('Власний запис');
    await frame.locator('.m-val').nth(1).locator('[contenteditable="plaintext-only"]').first().fill('2');
    await page.getByRole('button',{name:'Завершити редагування'}).click();
    assert.equal((await frame.locator('.m-val').nth(1).textContent()).trim(),'2');
    await selects.nth(0).selectOption('daily');
    await frame.locator('.doc-title').waitFor();
    await page.getByRole('button',{name:'Згенерувати довідку'}).click();
    await frame.locator('.post-text').first().waitFor();
    assert.equal(await frame.locator('.post-text').first().textContent(),'Перевірений текст редактора');
    await page.evaluate(()=>{reports.clear();document.getElementById('main').replaceChildren();reports.mount(document.getElementById('main'));});
    assert(await page.getByText('Увійдіть, щоб відкрити архів.').isVisible());
    assert.equal(external,0);assert.deepEqual(errors,[]);
    console.log(JSON.stringify({templates:results,preview:true,editing:true,approvalExport:true,logoutClears:true,externalRequests:external}));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
