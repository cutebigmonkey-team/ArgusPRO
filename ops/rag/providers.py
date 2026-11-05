"""Documented InferX shared endpoint; no paid model or endpoint substitution."""
import json
import os
import time
import urllib.error
import urllib.request
from index import encode

MODEL='deepseek-v4.1-flash-1017-basic'
BASE='https://model.inferx.net/endpoints/v1'

class ProviderError(Exception):
    def __init__(self,code,retry_after=0): self.code,self.retry_after=code,retry_after;super().__init__(code)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

class DeepSeek:
    name='deepseek'
    capabilities=frozenset({'chat','plan'})
    def __init__(self,env=None):
        env=os.environ if env is None else env
        self.key=env.get('DEEPSEEK_API_KEY') or env.get('INFERX_API_KEY','')
        self.base=env.get('DEEPSEEK_BASE_URL',BASE).rstrip('/')
        self.model=env.get('DEEPSEEK_MODEL',MODEL)
        if self.base!=BASE or self.model!=MODEL: raise ValueError('only_verified_basic_endpoint_allowed')
        self.max_context=max(4000,min(32000,int(env.get('AI_MAX_CONTEXT_TOKENS','16000'))))
        self.available=bool(self.key) and not any(c in self.key for c in '\r\n')
        self.opener=urllib.request.build_opener(NoRedirect())

    def complete(self,messages,index):
        if not self.available: raise ProviderError('provider_unconfigured')
        until=index.state('provider_backoff',0)
        if until>time.time(): raise ProviderError('rate_limit',int(until-time.time()))
        # Reserve every attempt durably; never automatically retry ambiguous POSTs.
        if not index.reserve('deepseek:minute',12,60) or not index.reserve('deepseek:day',1000,86400):
            raise ProviderError('rate_limit',60)
        body=encode({'model':self.model,'messages':messages,'stream':False,'max_tokens':2048}).encode()
        # UTF-8 bytes conservatively bound input tokens for mixed Ukrainian/JSON.
        if len(body)+2048>self.max_context: raise ProviderError('context_limit')
        request=urllib.request.Request(self.base+'/chat/completions',data=body,
            headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
        try:
            with self.opener.open(request,timeout=35) as response:
                raw=response.read(262145)
                if len(raw)>262144: raise ProviderError('invalid_response')
            value=json.loads(raw);choice=value['choices'][0]
            if choice.get('finish_reason')!='stop': raise ProviderError('incomplete_response')
            content=choice['message']['content']
            if not isinstance(content,str): raise ProviderError('invalid_response')
            return content
        except urllib.error.HTTPError as error:
            retry=error.headers.get('Retry-After','60')
            retry=min(3600,max(1,int(retry))) if retry.isdigit() else 60
            if error.code==429:
                index.set_state('provider_backoff',time.time()+retry)
                raise ProviderError('rate_limit',retry) from None
            raise ProviderError('provider_unavailable') from None
        except (OSError,TimeoutError,urllib.error.URLError): raise ProviderError('provider_unavailable') from None
        except (ValueError,KeyError,IndexError,TypeError): raise ProviderError('invalid_response') from None

class TypeSafe:
    """Keep the existing assessment integration; its System One API cannot chat."""
    name='typesafe'
    capabilities=frozenset({'assessment'})
    def __init__(self): self.available=bool(os.getenv('TYPESAFE_API_KEY'))

class Providers:
    def __init__(self,primary=None):
        self.primary=primary or DeepSeek()
        if os.getenv('AI_PRIMARY_PROVIDER','deepseek')!='deepseek': raise ValueError('unsupported_primary_chat_provider')
        fallback=os.getenv('AI_FALLBACK_PROVIDER','typesafe')
        if fallback not in ('','none','typesafe'): raise ValueError('unsupported_fallback')
        self.fallback=TypeSafe() if fallback=='typesafe' else None
    def status(self):
        return {'primary':self.primary.name,'configured':self.primary.available,
                'fallback':self.fallback.name if self.fallback else None,
                'fallback_chat_supported':False,'fallback_assessment_configured':bool(self.fallback and self.fallback.available)}
