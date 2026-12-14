// Exercise the built login and WASM shell against local, synthetic responses.
// Run from a cloud build with CHROME_PATH set, or pass firefox / webkit.
const {launch,pageFor,visit,base}=require('./site.cjs');
const path=require('node:path'),assert=require('node:assert/strict');
const dir=path.join(__dirname,'../../build-cloud-site');
const engine=process.argv[2]||'chromium';
async function signOut(page,info) {
  await page.locator('.sidebar__user-button').click();
  await page.locator('.sidebar__user-panel-item--danger').click();
  await page.locator('.modal-overlay').getByText('Вийти',{exact:true}).click();
  await page.locator('#cloud-login').waitFor();
  await page.reload();
  await page.locator('#signin-password:enabled').waitFor();
  assert.equal(info.calls.filter(p=>p==='/api/auth/logout').length,1);
  assert(!info.logged);
  assert(!await page.locator('#app-root').isVisible());
  assert.deepEqual(info.errors,[]);
}
async function run(){
 const browser=await launch(engine);
 try{
  const {page,info}=await pageFor(browser,dir,{logged:false});
  page.setDefaultTimeout(12000);
  await page.goto(base+'/#/');
  const password=page.locator('#login-password-input'),submit=page.locator('#signin-password');
  await submit.waitFor();
  const sampleAddress='demo@dsns.gov.ua';
  await page.locator('#login-username').fill(sampleAddress);
  await password.fill('test-only');
  await page.locator('[data-toggle="login-password-input"]').click();
  await page.locator('[data-account-action=reset]').click();
  await page.locator('#account-step').click();
  await page.locator('#account-password').fill('test-only');
  await page.locator('[data-toggle="account-password"]').click();
  await page.keyboard.press('Escape');
  assert.equal(await password.inputValue(),'');
  assert.equal(await password.getAttribute('type'),'password');
  assert.equal(await page.locator('#account-password').getAttribute('type'),'password');
  assert.equal(await page.locator('#account-password').inputValue(),'');
  assert(await page.locator('[data-account-action=reset]').evaluate(el=>el===document.activeElement));
  await password.fill('test-only');
  info.bad=true;
  await submit.click();
  await page.locator('#password-login-error:not(:empty)').waitFor();
  info.bad=false;info.offline=true;
  await submit.click();
  await page.waitForFunction(()=>document.getElementById('password-login-error').textContent.length>0 && !document.getElementById('signin-password').disabled);
  info.offline=false;info.delay=400;
  await submit.click();
  assert(await submit.isDisabled());
  await page.waitForFunction(()=>document.querySelectorAll('[data-argus-post-id]').length>=50);
  info.delay=0;
  assert.equal(await password.inputValue(),'');
  await page.reload();
  await page.locator('.sidebar__user-button').waitFor();
  await signOut(page,info);
  await page.close();
  console.log(engine,'PASS login, hidden password, invalid login, offline, delay, first 50, restore, explicit sign-out and reload');
  for(const route of ['/profile','/settings','/filters','/help']){
   const {page:p,info:i}=await pageFor(browser,dir);
   p.setDefaultTimeout(12000);
   await visit(p,route);
   if(route==='/settings'){
    const time=p.locator('input[list=argus-timezones]');
    await time.fill('Europe/Kyiv');await time.press('Tab');
    await p.getByText(/Приклад відображення.*Europe\/Kyiv/).waitFor();
    await time.fill('invalid');await time.press('Tab');
    await p.locator('input[aria-invalid=true]').waitFor();
    await time.fill('Europe/Kyiv');await time.press('Tab');
   }
   if(route==='/help'){
    const q=p.locator('.control-help input');
    await q.fill('відеостіну канали');
    assert.equal(await p.locator('.control-help details').count(),1);
    await p.locator('.control-help summary').click();
    assert.equal(await p.locator('.control-help details a').getAttribute('href'),'#/tv');
    await p.locator('.control-help-search button').click();
    assert(await p.locator('.control-help details').count()>1);
   }
   if(route==='/filters'){
    assert.deepEqual(await p.locator('nav[aria-label="Розділи з фільтрами"] a').evaluateAll(nodes=>nodes.map(n=>n.hash)),['#/','#/dsns','#/comments','#/keywords']);
   }
   if(route==='/profile'){
    await p.getByLabel('Ім’я в ARGUS').fill('Перевірка');
    await p.locator('.control-save').click();
    await p.locator('.control-status:not(:empty)').waitFor();
    await p.reload();
    await p.locator('.control-personal-profile').waitFor();
    assert.equal(await p.getByLabel('Ім’я в ARGUS').inputValue(),'Перевірка');
    await p.getByRole('button',{name:'Вийти з ARGUS'}).click();
    await p.locator('#cloud-login').waitFor();
    await p.reload();
    await p.locator('#signin-password:enabled').waitFor();
    assert(!i.logged);
   }else await signOut(p,i);
   assert.deepEqual(i.errors,[]);
   await p.close();
   console.log(engine,'PASS',route);
  }
  const {page:expired,info:expiredInfo}=await pageFor(browser,dir);
  await visit(expired,'/');
  expiredInfo.logged=false;
  await expired.reload();
  await expired.locator('#signin-password:enabled').waitFor();
  assert(!await expired.locator('#app-root').isVisible());
  assert.equal(await expired.locator('[data-argus-post-id]').count(),0);
  console.log(engine,'PASS expired session on reload');
 }finally{await browser.close()}
}
run().catch(error=>{console.error(error);process.exitCode=1});
