"""Package main Argus, /archive/ and /monitor/. No private data or fixtures."""
import json
import hashlib
import base64
import os
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit
root=Path(__file__).resolve().parents[1]
source=root/'frontend/cloud'
out=root/'build-cloud-site'
out.mkdir(exist_ok=True)
client=os.environ.get('ARGUS_GOOGLE_CLIENT_ID','')
folder=os.environ.get('ARGUS_DRIVE_FOLDER_ID','')
if client and not re.fullmatch(r'[\w-]+\.apps\.googleusercontent\.com',client): raise ValueError('Invalid public OAuth client ID')
if folder and not re.fullmatch(r'[A-Za-z0-9_-]{10,200}',folder): raise ValueError('Invalid folder ID')
if bool(client)!=bool(folder): raise ValueError('Configure both OAuth client and folder ID')
ai_url=os.environ.get('ARGUS_AI_BASE_URL','')
if ai_url:
    parsed=urlsplit(ai_url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise ValueError('ARGUS_AI_BASE_URL must be the verified HTTPS service origin')
# Default production auth origin. Actions injects ARGUS_AUTH_BASE_URL="" when the
# repo variable is unset — treat blank like missing. Disable explicitly with "off".
_auth_env=os.environ.get('ARGUS_AUTH_BASE_URL')
_auth_raw=(_auth_env or '').strip()
if not _auth_raw:
    auth_url='https://auth.argusnews.online'
elif _auth_raw.lower() in ('off','none','0','false'):
    auth_url=''
else:
    auth_url=_auth_raw
if auth_url:
    parsed=urlsplit(auth_url)
    if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise ValueError('ARGUS_AUTH_BASE_URL must be the password-auth service origin')
    if parsed.scheme=='http' and parsed.hostname not in ('localhost','127.0.0.1'):
        raise ValueError('ARGUS_AUTH_BASE_URL http is only allowed for localhost')
import subprocess
build_sha=os.environ.get('GITHUB_SHA') or subprocess.check_output(['git','-c','safe.directory=*','rev-parse','HEAD'],cwd=root,text=True).strip()
config='window.ARGUS_CLOUD_CONFIG = '+json.dumps({'clientId':client,'folderId':folder,'aiBaseUrl':ai_url,'authBaseUrl':auth_url,'buildSha':build_sha})+';\n'
web=root/'frontend/web'
for name in ('app.js','app.wasm'):
    if not (web/name).is_file(): raise ValueError('Compile ARGUS_CLOUD_APP=ON first: '+name)
expected={'.nojekyll'}
def copy(src,relative):
    target=out/relative;target.parent.mkdir(parents=True,exist_ok=True)
    raw=Path(src).read_bytes()
    if Path(relative).suffix in ('.js','.mjs','.css','.json','.html','.svg','.txt'):
        raw=raw.replace(b'\r\n',b'\n')
    target.write_bytes(raw);expected.add(relative)
for name in ('app.js','app.wasm','styles.css','archive.css','login-scene.css','login-theme.js'): copy(web/name,name)
for path in sorted((web/'icons').glob('*.svg')): copy(path,'icons/'+path.name)
copy(source/'workspace.html','index.html')
for name in ('product-skin.css','login-globe.svg'): copy(source/name,name)
copy(source/'argus-ai.mjs','argus-ai.mjs')
copy(source/'post-reader.mjs','post-reader.mjs')
for name in ('post-tone.mjs','post-tone-weights.mjs','analytics-preview.mjs','analytics-reader.mjs','workspace.mjs','account-form.mjs','workspace-data.mjs','dsns-units.mjs','workspace.css','mobile.css','drive.mjs','journal.mjs','catalog.mjs','analysis.mjs','analytics-view.mjs','typesafe-artifact.mjs','reports.mjs','daily-document.mjs','daily-events.mjs','daily-content.mjs','daily-topics.mjs','dsns-mentions.mjs','daily-sources.mjs','archive-report.mjs','analytics-date.mjs','keywords.mjs','comments.mjs','rag-chat.mjs','rag-chat.css','shell-load.mjs','runtime-perf.mjs','json-parse.mjs','archive-cache.mjs','feed-cache.mjs'): copy(source/name,name)
for name in ('television.mjs','television.css','tv-core.mjs','tv-player.mjs','tv-catalog.json','tv-hls.js','tv-shaka.js'): copy(source/name,name)
for name in ('tv-hls.js.LICENSE.txt','tv-shaka.js.LICENSE.txt'): copy(source/name,name)
for name in ('maps.mjs','maps.css','maps-catalog.mjs','maps-core.mjs','maps-geo.mjs','media-map.mjs','maplibre-gl.js','maplibre-gl.css'): copy(source/name,name)
for name in ('maplibre-gl.LICENSE.txt',): copy(source/name,name)
for name in ('preferences.mjs','control-center.mjs','control-center.css','web-push.mjs','push-post.mjs','help.mjs','interface-language.mjs'): copy(source/name,name)
for name in ('sw.js','manifest.webmanifest','pwa-icon-192.png','pwa-icon-512.png'): copy(source/name,name)
for name in ('daily.html','dsns-emblem.svg','daily-rescuer.webp'): copy(web/'report-templates'/name,'report-templates/'+name)
(out/'config.js').write_bytes(config.encode('utf-8'));expected.add('config.js')
# A browser can keep yesterday's loader while Pages serves today's WASM.
# Give the loader, its relative app.wasm and the ES module graph one release URL.
assets=sorted(name for name in expected if '/' not in name and name not in {'sw.js'} and name.endswith(('.js','.wasm','.mjs','.css','.json','.svg')))
# Keep the document layout and its renderer on the same release.
assets.extend(['report-templates/daily.html','report-templates/daily-rescuer.webp','report-templates/dsns-emblem.svg'])
digest=hashlib.sha256()
for name in assets:
    digest.update(name.encode()+b'\0'+hashlib.sha256((out/name).read_bytes()).digest())
bundle='assets/'+digest.hexdigest()[:24]+'/'
# Browsers compare the worker script byte-for-byte before offering an update.
worker=out/'sw.js'
worker.write_bytes(b'// Workspace bundle: '+bundle.encode('ascii')+b'\n'+worker.read_bytes())
html=(out/'index.html').read_text(encoding='utf-8')
html=html.replace("connect-src 'self'", "connect-src 'self' https://api.deepseek.com https://argus-inferx-gateway.pages.dev")
ai_integrity=base64.b64encode(hashlib.sha256((out/'argus-ai.mjs').read_bytes()).digest()).decode()
html=html.replace('</head>', '<script src="./argus-ai.mjs" type="module" integrity="sha256-'+ai_integrity+'" crossorigin="anonymous"></script></head>')
import html as html_module
if ai_url:
    origin=html_module.escape(ai_url.rstrip('/'),quote=True)
    html=html.replace("connect-src 'self'", "connect-src 'self' "+origin)
if auth_url:
    origin=html_module.escape(auth_url.rstrip('/'),quote=True)
    html=html.replace("connect-src 'self'", "connect-src 'self' "+origin)
# Preload exactly the static, same-origin workspace graph. These modules
# already have to evaluate before resumePasswordSession can start. Moving
# discovery into HTML flattens network latency without executing code early
# or fetching anything from the private archive before authentication.
static_module=re.compile(r'''(?m)^[ \t]*import[ \t]+(?:[^\r\n;]+?[ \t]+from[ \t]+)?["']\./([a-z0-9-]+\.mjs)["']''')
boot_modules=[]
def visit_boot_module(name):
    if name in boot_modules:
        return
    if name not in assets:
        raise ValueError('Missing static workspace module: '+name)
    boot_modules.append(name)
    for child in static_module.findall((out/name).read_text(encoding='utf-8')):
        visit_boot_module(child)
visit_boot_module('workspace.mjs')
theme_script='<script src="./login-theme.js">'
if html.count(theme_script)!=1:
    raise ValueError('Workspace module preload insertion point changed')
hints=''.join('<link rel="modulepreload" href="./'+name+'" crossorigin="anonymous">\n' for name in boot_modules)
html=html.replace(theme_script,hints+theme_script)
for name in assets:
    copy(out/name,bundle+name)
    html=html.replace('"./'+name+'"','"./'+bundle+name+'"')
(out/'index.html').write_text(html,encoding='utf-8')
for relative in ('archive','monitor'):
    target=out/relative;target.mkdir(exist_ok=True)
    for name in ('index.html','cloud.css','app.mjs','drive.mjs','journal.mjs','catalog.mjs','analysis.mjs','analytics-view.mjs','typesafe-artifact.mjs','analytics-date.mjs','coverage.mjs','publication-check.mjs','preferences.mjs','json-parse.mjs','archive-cache.mjs'):
        copy(source/name,relative+'/'+name)
    for name in ('login-scene.css','login-theme.js'):
        copy(web/name,relative+'/'+name)
    if auth_url:
        sub=html_module.escape(auth_url.rstrip('/'),quote=True)
        page=(target/'index.html').read_text(encoding='utf-8')
        page=page.replace('connect-src https://www.googleapis.com', 'connect-src '+sub+' https://www.googleapis.com')
        (target/'index.html').write_text(page,encoding='utf-8')
    (target/'config.js').write_bytes(config.encode('utf-8'))
    expected.add(relative+'/config.js')
(out/'.nojekyll').touch()
(out/'release.json').write_text(json.dumps({'source_commit':build_sha,'bundle':bundle,
    'files':{name:hashlib.sha256((out/bundle/name).read_bytes()).hexdigest() for name in assets}},indent=2),encoding='utf-8')
expected.add('release.json')
# Reject stale files if this output directory was reused for another kind of build.
if {p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()}!=expected: raise ValueError('Unexpected file in Pages output')
print('Main Argus: /, archive: /archive/, monitor: /monitor/. No private data or fixtures included.')
