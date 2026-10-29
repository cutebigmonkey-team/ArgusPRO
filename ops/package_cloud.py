"""Package two static shells. Never read Drive or include data/tokens in Pages."""
import json
import os
from pathlib import Path
import re
import shutil
root=Path(__file__).resolve().parents[1]
source=root/'frontend/cloud'
out=root/'build-cloud-site'
out.mkdir(exist_ok=True)
client=os.environ.get('ARGUS_GOOGLE_CLIENT_ID','')
folder=os.environ.get('ARGUS_DRIVE_FOLDER_ID','')
if client and not re.fullmatch(r'[\w-]+\.apps\.googleusercontent\.com',client): raise ValueError('Invalid public OAuth client ID')
if folder and not re.fullmatch(r'[A-Za-z0-9_-]{10,200}',folder): raise ValueError('Invalid folder ID')
if bool(client)!=bool(folder): raise ValueError('Configure both OAuth client and folder ID')
config='window.ARGUS_CLOUD_CONFIG = '+json.dumps({'clientId':client,'folderId':folder})+';\n'
for relative in ('','monitor'):
    target=out/relative;target.mkdir(exist_ok=True)
    for name in ('index.html','cloud.css','app.mjs','drive.mjs','catalog.mjs'):
        shutil.copyfile(source/name,target/name)
    (target/'config.js').write_text(config,encoding='utf-8')
(out/'.nojekyll').touch()
# Reject stale files if this output directory was reused for another kind of build.
expected={'.nojekyll'}|{prefix+name for prefix in ('','monitor/') for name in ('index.html','cloud.css','app.mjs','drive.mjs','catalog.mjs','config.js')}
if {p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()}!=expected: raise ValueError('Unexpected file in Pages output')
print('Two private-data shells built: / and /monitor/. No archive data included.')
