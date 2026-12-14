// Isolated screen tests. Only local styles, UI modules and synthetic data are served.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const playwright = require('playwright');

const root = path.resolve(process.env.ARGUS_QA_ROOT || path.join(__dirname,'..'), 'frontend');
const evidence = process.env.ARGUS_QA_DIR;
const sizes = [[360,800],[390,844],[412,915],[768,1024],[1024,768],[1366,768],[1920,1080],[2560,1440],[3840,2160]];
const styles = ['styles.css','archive.css','workspace.css','mobile.css','product-skin.css','control-center.css'];
const screens = ['keywords','notifications','argus-ai'];
const modules = new Set(['keywords','control-center','catalog','json-parse','preferences','web-push','help','interface-language','argus-ai'].map(name=>name+'.mjs'));
const fixtures = {
  'workspace.mjs': `
    window.ArgusCloud={control:{mount(){}},logout(){}};
    window.ui={saves:[],sent:[],prompts:0,fail:false,
      words:['Пожежа','Евакуація','ДСНС','Обмеження руху','Підтоплення','Пошуково-рятувальні роботи']
        .map((word,i)=>({word,id:String(i)}))};
    Object.defineProperty(window,'Notification',{value:{permission:'default',
      requestPermission:async()=>{ui.prompts++;return 'denied';}}});
  `,
  'drive.mjs': `
    export const readKeywords=async()=>{
      if(ui.fail)throw Error('SYNTHETIC INTERNAL ERROR');
      return structuredClone(ui.words);
    };
    export const writeKeyword=async(id,word)=>{
      if(ui.fail)throw Error('SYNTHETIC INTERNAL ERROR');
      const row={id:id??String(ui.words.length),word};
      ui.words=ui.words.filter(r=>r.id!==row.id);
      if(word!==null)ui.words.push(row);
      return row;
    };
    export const supportsHostedClaude=()=>true;
    export const emptyArchive=()=>({items:[]});
    export const askHaiku=async (messages,signal)=>{
      ui.sent.push(messages);
      if(ui.pause)return new Promise((resolve,reject)=>{
        signal.addEventListener('abort',()=>{ui.aborted=true;reject(signal.reason);},{once:true});
      });
      return {answer:'Тестова відповідь'};
    };
  `,
  'workspace-data.mjs': 'export const toPost=value=>value;'
};

async function mount(page, screen) {
  await page.goto('https://argus-ui.invalid/?screen='+screen+'#/'+screen);
  await page.evaluate(async screen=>{
    const main=document.querySelector('main');
    if(screen==='keywords'){
      const {createKeywords}=await import('/keywords.mjs');
      ui.keywords=createKeywords();ui.keywords.mount(main);await ui.keywords.refresh();
    }else if(screen==='notifications'){
      const {createControlCenter}=await import('/control-center.mjs');
      const {defaults}=await import('/preferences.mjs');
      ui.control=createControlCenter({
        readIdentity:async()=>({role:'reader',provider:'password'}),
        readPreferences:async()=>({value:defaults(),version:null}),
        savePreferences:async value=>{ui.saves.push(value);return {value,version:'1'};}
      });
      await ui.control.load();ui.control.mount(main,screen);
    }else{
      await import('/argus-ai.mjs');await ArgusCloud.mountAi(main);
    }
  },screen);
}

async function testKeywords(page) {
  const search=page.getByRole('searchbox'), input=page.getByLabel('Слово або фраза',{exact:true});
  const rows=page.locator('.cloud-keywords li');
  await search.fill('ДСНС');
  assert.equal(await rows.count(),1);
  const edit=rows.getByRole('button',{name:/Редагувати/});
  await edit.focus();
  await page.evaluate(()=>ui.keywords.refresh());
  assert(await edit.evaluate(n=>document.activeElement===n),'refresh preserves focus');
  await search.fill('неіснуюче');
  assert.equal(await rows.count(),0);
  await page.getByRole('button',{name:'Очистити пошук'}).click();
  await input.fill('  дснс  ');await input.press('Enter');
  await page.getByText('Таке ключове слово вже є.').waitFor();
  assert.equal(await rows.count(),6);
  await page.evaluate(()=>ui.fail=true);
  await input.fill('Нова фраза');await input.press('Enter');
  await page.getByText(/Не вдалося підтвердити зміну/).waitFor();
  assert.equal(await input.inputValue(),'Нова фраза');
  assert.doesNotMatch(await page.locator('main').innerText(), /SYNTHETIC INTERNAL ERROR/);
  await page.evaluate(()=>ui.fail=false);
  const text='<b>Перевірка</b>';
  await input.fill(text);await input.press('Enter');
  const current=rows.filter({hasText:text});
  await current.waitFor();
  assert.equal(await current.locator('b').count(),0);
  await current.getByRole('button',{name:/Редагувати/}).click();
  assert.equal(await input.inputValue(),text);
  await input.press('Escape');assert.equal(await input.inputValue(),'');
  await current.getByRole('button',{name:/Редагувати/}).click();
  await input.fill('Гроза');await input.press('Enter');
  const renamed=rows.filter({hasText:'Гроза'});
  await renamed.waitFor();
  page.once('dialog',d=>d.accept());await renamed.getByRole('button',{name:/Видалити/}).click();
  assert.equal(await rows.count(),6);
  await page.evaluate(async()=>{ui.fail=true;await ui.keywords.refresh();});
  assert.doesNotMatch(await page.locator('main').innerText(), /SYNTHETIC INTERNAL ERROR/);
  await page.evaluate(()=>ui.fail=false);
  await page.getByRole('button',{name:'Повторити'}).click();
  await page.evaluate(async()=>{
    ui.words=Array.from({length:1000},(_,i)=>({id:String(i),word:'Термін '+i}));await ui.keywords.refresh();
  });
  assert.equal(await rows.count(),50);
  await page.getByRole('button',{name:'Наступна'}).click();
  assert.equal(await rows.count(),50);
  await page.getByRole('button',{name:'Попередня'}).click();
  assert(await page.getByRole('button',{name:'Попередня'}).isDisabled());
  await search.fill('Термін 999');assert.equal(await rows.count(),1);
  await rows.getByRole('link').click();
  assert.equal(await page.evaluate(()=>ui.keywords.selectedWord()),'Термін 999');
}

async function testNotifications(page) {
  assert.equal(await page.evaluate(()=>ui.prompts),0);
  const words=page.getByLabel('Ключові слова через кому');
  await page.getByLabel('Нові публікації').check();
  await words.fill(Array(51).fill('слово').join(','));
  await words.press('Enter');
  assert.equal(await words.getAttribute('aria-invalid'),'true');
  assert.equal(await page.evaluate(()=>ui.saves.length),0);
  await words.fill(' ДСНС, , злива ');
  await page.getByLabel('ID джерел через кому').fill('id1, id2');
  await page.getByLabel('Мінімальний інтервал').selectOption('300');
  await page.getByLabel('Пріоритет').selectOption('critical');
  await page.getByLabel('Сповіщення браузера').check();
  const save=page.getByRole('button',{name:'Зберегти'});
  await save.click();
  assert.equal(await page.evaluate(()=>ui.saves.length),0);
  await page.getByRole('button',{name:'Надати дозвіл браузера'}).click();
  assert.equal(await page.evaluate(()=>ui.prompts),1);
  await page.getByText(/Дозвіл заблоковано/).waitFor();
  await page.getByLabel('Сповіщення браузера').uncheck();
  await words.press('Enter');
  assert.deepEqual(await page.evaluate(()=>ui.saves[0].notifications),{
    enabled:true,keywords:['ДСНС','злива'],sources:['id1','id2'],
    errors:false,sound:false,push:false,frequency:300,priority:'critical'
  });
  await page.evaluate(()=>{window.AudioContext=undefined;});
  await page.getByLabel('Звуковий сигнал').check();
  await save.click();
  await page.getByText(/Не вдалося відтворити звук/).waitFor();
  assert.equal(await page.evaluate(()=>ui.saves[1].notifications.sound),true);
}

async function testChat(page){
  const input=page.getByLabel('Запит до ARGUS AI');
  await page.getByRole('button',{name:/Огляд новин/}).click();
  assert.equal(await page.getByLabel('Режим AI').inputValue(),'archive');
  assert.match(await input.inputValue(),/24 години/);
  await page.locator('.rag-search-options summary').click();
  await page.locator('.rag-filters input').first().fill('2026-05-01');
  await page.getByRole('button',{name:'Скинути фільтри'}).click();
  assert.equal(await page.locator('.rag-filters input').first().inputValue(),'');
  await page.getByLabel('Режим AI').selectOption('general');
  assert.equal(await page.locator('.rag-search-options').isVisible(),false);
  await input.fill('Рядок 1');await input.press('Shift+Enter');
  assert.equal(await page.evaluate(()=>ui.sent.length),0);
  await input.press('Enter');await page.getByText('Тестова відповідь').waitFor();
  await page.getByRole('button',{name:'Редагувати'}).click();
  await input.press('Escape');assert.equal(await input.inputValue(),'');
  await page.getByRole('button',{name:'Нова розмова'}).click();
  assert.equal(await page.locator('.rag-message').count(),0);
  await page.evaluate(()=>ui.pause=true);
  await input.fill('Чернетка');await input.press('Enter');
  await page.getByRole('button',{name:'Зупинити'}).click();
  await page.waitForFunction(()=>ui.aborted && !document.querySelector('textarea').readOnly);
  assert.equal(await input.inputValue(),'Чернетка');
  await page.evaluate(async()=>{
    ArgusCloud.logout();
    await ArgusCloud.mountAi(document.querySelector('main'));
  });
  assert.equal(await input.inputValue(),'');
  assert.equal(await page.locator('.rag-message').count(),0);
  assert.doesNotMatch(await page.locator('main').innerText(), /Чернетка|Рядок 1/);
}

(async()=>{
  const engine=process.env.ARGUS_QA_BROWSER||'chromium';
  const browser=await playwright[engine].launch({executablePath:engine==='chromium'?process.env.CHROME_PATH:undefined});
  try{
    const page=await browser.newPage({viewport:{width:1366,height:768}});
    page.setDefaultTimeout(4000);
    const errors=[];page.on('pageerror',err=>errors.push(err.message));
    await page.route('**/*',route=>{
      const {hostname,pathname}=new URL(route.request().url()), name=pathname.slice(1);
      if(hostname!=='argus-ui.invalid')return route.abort();
      if(!name)return route.fulfill({contentType:'text/html',body:`<!doctype html><html lang="uk"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1"><title>ARGUS UI test</title>
        ${styles.map(n=>'<link rel="stylesheet" href="/'+n+'">').join('')}
        <body class="cloud-authenticated"><div id="cloud-login" hidden></div>
        <div id="app-root"><div class="dashboard-shell"><div class="dashboard-shell__wrapper">
        <main class="dashboard-shell__main"></main></div></div></div>
        <script type="module" src="/workspace.mjs"></script></body></html>`});
      if(Object.hasOwn(fixtures,name))return route.fulfill({contentType:'text/javascript',body:fixtures[name]});
      if(!modules.has(name)&&!styles.includes(name))return route.fulfill({status:404});
      const dir=styles.slice(0,2).includes(name)?'web':'cloud';
      return route.fulfill({contentType:modules.has(name)?'text/javascript':'text/css',path:path.join(root,dir,name)});
    });
    if(evidence)fs.mkdirSync(evidence,{recursive:true});
    for(const screen of screens){
      await page.setViewportSize({width:1366,height:768});
      await mount(page,screen);
      if(process.env.ARGUS_QA_AXE)await page.addScriptTag({path:require.resolve('axe-core/axe.min.js')});
      for(const dark of [false,true]){
        await page.evaluate(async dark=>{
          document.documentElement.classList.toggle('dark',dark);
          const transitions=document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity);
          await Promise.allSettled(transitions.map(a=>a.finished));
        },dark);
        for(const [width,height] of sizes){
          await page.setViewportSize({width,height});
          if(evidence && [390,1366].includes(width)){
            await page.screenshot({animations:'disabled',path:path.join(evidence,screen+'-'+width+(dark?'-dark':'')+'.png')});
          }
          const overflow=await page.locator('main').evaluate(n=>n.scrollWidth-n.clientWidth);
          if(!process.env.ARGUS_QA_BASELINE)assert.ok(overflow<=1,screen+' horizontal overflow at '+width+': '+overflow);
          if(process.env.ARGUS_QA_AXE && [390,1366].includes(width)){
            const violations=await page.evaluate(async()=>{
              const result=await axe.run(document.querySelector('main'),{
                runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}
              });
              return result.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>n.target)}));
            });
            console.log('axe',screen,width,dark?'dark':'light',JSON.stringify(violations));
            if(!process.env.ARGUS_QA_BASELINE)assert.deepEqual(violations,[]);
          }
        }
      }
      if(!process.env.ARGUS_QA_BASELINE){
        await page.setViewportSize({width:390,height:844});
        await ({keywords:testKeywords,notifications:testNotifications,'argus-ai':testChat})[screen](page);
      }
      console.log(engine,screen,process.env.ARGUS_QA_BASELINE?'baseline rendered':'passed');
    }
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
