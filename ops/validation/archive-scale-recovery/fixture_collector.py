"""Test-only network boundary: real collector/parser/browser pool, fixture bytes.
No production transport policy changes; this entrypoint is never deployed.
"""
import asyncio,json,sys
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0,'/app/ops/collect')
import run,http_pool,browser_pool
hosts={'a.fixture.invalid','b.fixture.invalid'}

def public_host(host):
    if host not in hosts:raise AssertionError('unexpected fixture hostname: '+str(host))

def request(url,headers,timeout,*,response_headers=None):
    parts=urlsplit(url);public_host(parts.hostname)
    if parts.path=='/robots.txt':return b'User-agent: *\nAllow: /\n',url
    if parts.path=='/feed':
        if response_headers is not None:response_headers['etag']='fixture-v1'
        return Path('/tmp/argus-full-cycle/fixtures/'+parts.hostname+'.xml').read_bytes(),url
    # RSS metrics/detail probes are deliberately unavailable in this fixture.
    import io,urllib.error
    raise urllib.error.HTTPError(url,404,'fixture missing',{},io.BytesIO(b''))

run.public_host=public_host
http_pool.request=request
original_run=run.run
original_close=browser_pool.LazyBrowser.close
# Exercise the actual LazyBrowser/context semaphore while the real collector
# tasks execute; do not replace parsing, admission, normalization or spooling.
original_context=browser_pool.LazyBrowser.new_context
instances=[]
rendered=None
original_init=browser_pool.LazyBrowser.__init__
def init(self,*args,**kwargs):
    original_init(self,*args,**kwargs);instances.append(self)
browser_pool.LazyBrowser.__init__=init
async def close(self):
    if rendered is not None:await rendered.wait()
    context=getattr(self,'_validation_context',None)
    if context is not None:await context.close()
    await original_close(self)
    with Path('/tmp/argus-full-cycle/browser-cleanup.jsonl').open('a') as stream:
        stream.write(json.dumps({'closed':True,'contexts':len(self.browser.contexts) if self.browser else 0})+'\n')
browser_pool.LazyBrowser.close=close
async def instrumented(args):
    global rendered
    rendered=asyncio.Event()
    task=asyncio.create_task(original_run(args))
    try:
        while not instances and not task.done():await asyncio.sleep(.01)
        if instances:
            context=await original_context(instances[-1])
            instances[-1]._validation_context=context
            try:
                page=await context.new_page()
                await page.set_content('<article>ARGUS collection fixture browser</article>')
                assert await page.locator('article').inner_text()=='ARGUS collection fixture browser'
                rendered.set()
                await task
            finally:await context.close()
        else:await task
    finally:
        rendered.set()
        if not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)
run.run=instrumented
# Execute only the real CLI block using the instrumented module globals.
import textwrap
main=Path('/app/ops/collect/run.py').read_text().split("if __name__=='__main__':",1)[1]
exec(compile(textwrap.dedent(main),'/app/ops/collect/run.py','exec'),run.__dict__)
