"""Fetch version-pinned official distributions, retaining their license headers."""
import hashlib,json,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
PACKAGES={'tv-hls.js':('hls.js','1.7.3','dist/hls.min.js'),'tv-shaka.js':('shaka-player','4.16.8','dist/shaka-player.compiled.js')}
if __name__=='__main__':
 records=[]
 for name,(package,version,path) in PACKAGES.items():
  url=f'https://cdn.jsdelivr.net/npm/{package}@{version}/{path}'
  with urllib.request.urlopen(url,timeout=40) as r:data=r.read(3_000_000)
  if len(data)<100000:raise ValueError('Invalid distribution')
  (ROOT/'frontend/cloud'/name).write_bytes(data)
  with urllib.request.urlopen(f'https://cdn.jsdelivr.net/npm/{package}@{version}/LICENSE',timeout=40) as r:license_text=r.read(50000)
  (ROOT/'frontend/cloud'/(name+'.LICENSE.txt')).write_bytes(license_text)
  records.append(dict(file=name,package=package,version=version,url=url,sha256=hashlib.sha256(data).hexdigest()))
 (ROOT/'docs/tv-player-dependencies.json').write_text(json.dumps(records,indent=2)+'\n',encoding='utf-8')
 print(json.dumps(records))
