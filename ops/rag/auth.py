"""Reuse the signed-in user's Drive permission; never trust browser-supplied roles."""
import hashlib
import json
import re
import urllib.request
from providers import NoRedirect

class DriveAuth:
    def __init__(self,folder,roles=None,opener=None):
        if not re.fullmatch(r'[A-Za-z0-9_-]{10,200}',folder): raise ValueError('folder_required')
        self.folder,self.roles=folder,roles or {}
        self.opener=opener or urllib.request.build_opener(NoRedirect())

    def read(self,path,token):
        request=urllib.request.Request('https://www.googleapis.com/drive/v3/'+path,
            headers={'Authorization':'Bearer '+token,'Accept':'application/json'})
        try:
            with self.opener.open(request,timeout=12) as response: raw=response.read(16385)
            if len(raw)>16384: raise PermissionError('auth_failed')
            return json.loads(raw)
        except Exception: raise PermissionError('auth_failed') from None

    def authenticate(self,authorization):
        if not authorization.startswith('Bearer '): raise PermissionError('auth_required')
        token=authorization[7:]
        if not 10<=len(token)<=4096 or any(c.isspace() for c in token): raise PermissionError('invalid_token')
        folder=self.read('files/'+self.folder+'?fields=id,mimeType,trashed&supportsAllDrives=true',token)
        if folder.get('id')!=self.folder or folder.get('trashed') or folder.get('mimeType')!='application/vnd.google-apps.folder':
            raise PermissionError('archive_access_denied')
        user=self.read('about?fields=user(permissionId)',token).get('user',{})
        identifier=user.get('permissionId')
        if not isinstance(identifier,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',identifier): raise PermissionError('identity_missing')
        # Explicit owner-managed roles can narrow archive readers or enable internal reading.
        policy=self.roles.get(identifier,{'access':['public'],'origins':['general','dsns','unknown']})
        access=[a for a in policy.get('access',[]) if a in ('public','internal','restricted')]
        origins=[o for o in policy.get('origins',[]) if o in ('general','dsns','unknown')]
        if not access or not origins: raise PermissionError('role_denied')
        return {'id':hashlib.sha256((self.folder+':'+identifier).encode()).hexdigest(),'access':access,'origins':origins}
