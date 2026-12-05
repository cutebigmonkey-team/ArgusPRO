#!/usr/bin/env python3
"""One-shot commissioning probe: never targets an existing file. No TypeSafe calls."""
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import sys
import time
from urllib.parse import urlencode

HOST = 'www.googleapis.com'
SCOPE = 'https://www.googleapis.com/auth/drive.file'
IDENT = re.compile(r'[A-Za-z0-9_-]{8,160}\Z')
STRONG = re.compile(r'"[!#-~]{1,246}"\Z')
TOKEN = re.compile(r'[A-Za-z0-9._~+/-]{10,4096}={0,2}\Z')

class Stop(Exception):
    pass

def require(ok, reason):
    if not ok:
        raise Stop(reason)

def dg(s):
    return hashlib.sha256(s.encode()).hexdigest()

class Transport:
    def __init__(self, token):
        self.token, self.calls = token, 0
        self.end = time.monotonic() + 65

    def __call__(self, method, path, body=None, match=None, introspect=False):
        self.calls += 1
        require(self.calls <= 14 and time.monotonic() < self.end, 'request_bound')
        headers = {'Accept-Encoding': 'identity', 'Content-Type': 'application/json'}
        host = HOST
        if introspect:
            require(method == 'POST' and path == '/tokeninfo', 'token_endpoint')
            host = 'oauth2.googleapis.com'
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
            body = urlencode({'access_token': self.token}).encode()
        else:
            headers['Authorization'] = 'Bearer ' + self.token
        if match is not None:
            require(isinstance(match,str) and STRONG.fullmatch(match), 'strong_etag_required')
            headers['If-Match'] = match
        conn = http.client.HTTPSConnection(host, timeout=5, context=ssl.create_default_context())
        try:
            conn.request(method,path,body=body,headers=headers)
            r = conn.getresponse()
            if r.status not in (200, 201):
                return r.status,b''
            data = r.read(8193)
            require(len(data) <= 8192, 'response_bound')
            return r.status,data
        finally:
            conn.close()

def js(value):
    return json.dumps(value, separators=(',', ':')).encode()

def probe(req, folder, client):
    def meta(method,path,body=None,**kw):
        code,raw=req(method,path,body,**kw)
        require(code in (200,201), 'metadata_http_' + str(code))
        return json.loads(raw)
    claims=meta('POST','/tokeninfo', introspect=True)
    require(set(claims.get('scope','').split())=={SCOPE} and
            (claims.get('azp') or claims.get('issued_to') or claims.get('aud'))==client
            and int(claims.get('expires_in',0))>90,'runner_scope_or_client')
    if folder:
        fields='id,mimeType,ownedByMe,shared,trashed,capabilities(canAddChildren)'
        p=meta('GET','/drive/v3/files/'+folder+'?'+urlencode({'fields':fields}))
        require(p.get('id')==folder and p.get('mimeType')=='application/vnd.google-apps.folder'
                and p.get('ownedByMe') is True and p.get('shared') is False and p.get('trashed') is False
                and p.get('capabilities',{}).get('canAddChildren') is True, 'private_parent_required')
    ids=meta('GET','/drive/v3/files/generateIds?count=1&space=drive').get('ids')
    require(isinstance(ids,list) and len(ids)==1 and isinstance(ids[0],str)
            and IDENT.fullmatch(ids[0]) and ids[0]!=folder,'generated_id_required')
    ident=ids[0]
    marker=secrets.token_hex(16)
    title='argus-cas-probe-'+marker+'.json'
    spec=dict(id=ident,name=title,mimeType='application/json',appProperties={'argusProbe':marker})
    if folder:
        spec['parents']=[folder]
    mout='id,name,mimeType,parents,ownedByMe,shared,trashed,isAppAuthorized,appProperties'
    created=meta('POST','/drive/v3/files?'+urlencode({'fields':mout}),js(spec))
    require(all(created.get(k)==v for k,v in spec.items()) and created.get('ownedByMe') is True
            and created.get('shared') is False and created.get('trashed') is False
            and created.get('isAppAuthorized') is True, 'private_probe_identity_unconfirmed')
    path='/drive/v2/files/'+ident
    upload='/upload/drive/v2/files/'+ident+'?uploadType=media&fields=id'
    def etag():
        data=meta('GET',path+'?fields=id,etag')
        tag=data.get('etag')
        require(data.get('id')==ident and isinstance(tag,str) and STRONG.fullmatch(tag),'strong_etag_required')
        return tag
    def readback(expected):
        code,value=req('GET',path+'?alt=media')
        require(code==200 and value==expected,'media_readback_failed')
    good=js({'probe':marker,'version':1})
    stale=js({'probe':marker,'version':2})
    try:
        first=etag()
        code,reply=req('PUT',upload,good,match=first)
        require(code==200 and json.loads(reply).get('id')==ident,'positive_write_failed')
        readback(good)
        second=etag()
        require(second!=first,'etag_not_rotated')
        code,_=req('PUT',upload,stale,match=first)
        require(code==412,'stale_write_not_rejected')
        readback(good)
        require(etag()==second,'post_stale_etag_changed')
    finally:
        # Soft trash ONLY this freshly generated and identity-checked disposable object.
        # The content is random synthetic data, so interrupted cleanup cannot expose a post.
        c,b=req('PATCH','/drive/v3/files/'+ident+'?fields=id,trashed',js({'trashed':True}))
        require(c==200 and json.loads(b)=={'id':ident,'trashed':True},'disposable_cleanup_unconfirmed')
    return {'status':'disposable_cas_verified','route':'drive-v2-media-put-v1','measured_at':int(time.time()),
            'disposable_location':('pinned_private_folder' if folder else 'private_my_drive_root'),'probe_folder_sha256':(dg(folder) if folder else None),'disposable_id_sha256':dg(ident),'positive_readback':True,
            'stale_precondition_412':True,'stale_readback_unchanged':True,'production_pointer_tested':False}

def refresh_runner(raw, client):
    # Existing protected ARGUS DriveStore JSON; fixed Google endpoint, in-memory only,
    # single exchange requesting drive.file. Actual granted scope checked by probe().
    require(isinstance(raw,str) and 0<len(raw)<=32768,'scoped_runner_token_missing')
    info=json.loads(raw)
    require(isinstance(info,dict) and info.get('client_id')==client and
            all(isinstance(info.get(k),str) and 1<=len(info[k])<=8192
                for k in ('client_secret','refresh_token')),'runner_oauth_binding')
    data=urlencode({'grant_type':'refresh_token','client_id':client,
                    'client_secret':info['client_secret'],'refresh_token':info['refresh_token'],
                    'scope':SCOPE}).encode()
    conn=http.client.HTTPSConnection('oauth2.googleapis.com',timeout=5,context=ssl.create_default_context())
    try:
        conn.request('POST','/token',body=data,headers={'Content-Type':'application/x-www-form-urlencoded'})
        r=conn.getresponse()
        require(r.status==200,'runner_refresh_rejected')
        body=r.read(8193)
        require(len(body)<=8192,'refresh_response_bound')
        result=json.loads(body)
        require(result.get('token_type','').lower()=='bearer','invalid_token_type')
        return result.get('access_token')
    finally:
        conn.close()

def main():
    try:
        token=os.environ.get('ARGUS_TYPESAFE_DRIVE_RUNNER_TOKEN','')
        folder=os.environ.get('ARGUS_TYPESAFE_PROBE_FOLDER_ID','')
        client=os.environ.get('ARGUS_TYPESAFE_RUNNER_OAUTH_CLIENT_ID','')
        raw=os.environ.get('ARGUS_DRIVE_OAUTH','')
        require(token or raw,'scoped_runner_token_missing')
        require((not folder or IDENT.fullmatch(folder)) and 5<=len(client)<=255,'runner_pins_missing')
        if not token:
            token=refresh_runner(raw,client)
        require(isinstance(token,str) and TOKEN.fullmatch(token),'scoped_runner_token_missing')
        result=probe(Transport(token),folder,client)
    except Stop as e:
        print(json.dumps({'status':'not_verified','reason':str(e)}))
        return 1
    except Exception:
        print('{"status":"not_verified","reason":"transport_or_format_unconfirmed"}')
        return 1
    print(json.dumps(result,sort_keys=True))
    return 0

if __name__=='__main__':
    sys.exit(main())
