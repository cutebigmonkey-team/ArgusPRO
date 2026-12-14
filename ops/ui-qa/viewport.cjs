// Exercise the packaged workspace, without live providers or local HTTP servers.
// Pass chromium, chrome (CHROME_TEST), firefox, or webkit. With AXE_PATH set,
// the audit also checks WCAG rules in the top-level document at 1366 pixels.
const {launch,pageFor,visit,paths,sizes,base}=require('./site.cjs');
const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const dir=path.resolve(__dirname,'../../build-cloud-site');
const engine=process.argv[2]||'chromium';
const evidence=process.env.ARGUS_TEST_OUTPUT;
const axe=process.env.AXE_PATH?fs.readFileSync(process.env.AXE_PATH,'utf8'):null;
const result=[],serious={};
async function main(){
 const browser=await launch(engine);
 try{
  for(const route of ['/login',...paths]){
   const name=route.slice(1)||'feed';
   const {page,info}=await pageFor(browser,dir,{logged:route!='/login'});
   page.setDefaultTimeout(15000);
   try{
    if(route==='/login'){
      await page.goto(base+'/#/');
      await page.waitForSelector('#signin-password:enabled');
    }else await visit(page,route);
    if(['/', '/dsns'].includes(route))await page.waitForSelector('[data-argus-post-id]');
    if(route==='/comments')await page.waitForSelector('.cloud-comments');
    await page.evaluate(()=>document.fonts.ready);
    for(const [width,height] of sizes){
     await page.setViewportSize({width,height});
     await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
     const geometry=await page.evaluate(()=>{
       const root=document.documentElement,button=document.querySelector('.argus-filter-fab');
       const bar=document.querySelector('.argus-tabbar');
       const collision=button?.getClientRects().length && bar?.getClientRects().length
         ? button.getBoundingClientRect().top<bar.getBoundingClientRect().top ||
           [...bar.children].some(item=>item.getBoundingClientRect().right>button.getBoundingClientRect().left+1)
         : false;
       return {overflow:root.scrollWidth-root.clientWidth,collision};
     });
     if(evidence&&[390,1366].includes(width)){
       fs.mkdirSync(evidence,{recursive:true});
       await page.screenshot({path:path.join(evidence,name+'-'+width+'.png'),animations:'disabled'});
     }
     if(axe&&width===1366){
       await page.evaluate(axe);
       serious[name]=await page.evaluate(async()=> (await window.axe.run(document,{
         runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa','wcag22aa']}
       })).violations.map(v=>({id:v.id,impact:v.impact,count:v.nodes.length,targets:v.nodes.slice(0,3).map(n=>n.target)})));
     }
     result.push({name,width,height,...geometry,errors:[...new Set(info.errors)],warnings:[...new Set(info.warnings)]});
    }
   }catch(error){result.push({name,exception:error.message.slice(0,240)});}
   finally{await page.close();}
  }
 }finally{await browser.close();}
 console.log(JSON.stringify({engine,result,serious},null,2));
 assert.equal(result.length,(paths.length+1)*sizes.length);
 assert.deepEqual(result.filter(r=>r.exception||r.overflow>1||r.collision||r.errors.length),[]);
 assert.deepEqual(Object.values(serious).flat(),[]);
}
main().catch(error=>{console.error(error);process.exitCode=1});
