"""Build a clean single-PC distribution; never package runtime data or credentials."""
import argparse
import hashlib
from pathlib import Path
import zipfile
import sys

root=Path(__file__).resolve().parents[1]
source=root/'ops/local-storage'
sys.path.insert(0,str(source))
import importlib.util
spec=importlib.util.spec_from_file_location('installer',source/'install-app.py')
installer=importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
parser=argparse.ArgumentParser()
parser.add_argument('--shell',required=True)
parser.add_argument('--output',default='build-desktop/Argus-Single-PC.zip')
args=parser.parse_args()
shell=Path(args.shell).read_bytes()
output=Path(args.output)
output.parent.mkdir(parents=True,exist_ok=True)
names=set(installer.APP)|set(installer.LAUNCHERS)|{'install-app.py','Install-Argus.ps1','Install-Argus.cmd','setup-local.ps1'}
files={name:(source/name).read_bytes() for name in sorted(names)}
files['vendor/'+installer.WHEEL]=(source/'vendor'/installer.WHEEL).read_bytes()
files['shell.zip']=shell
files['shell.zip.sha256']=(hashlib.sha256(shell).hexdigest()+'\n').encode()
files['START-HERE.md']=(root/'docs/single-pc.md').read_bytes()
files['SHA256SUMS.txt']=''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n' for name,data in sorted(files.items())).encode()
with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as bundle:
    for name,data in files.items(): bundle.writestr('Argus-Single-PC/'+name,data)
output.with_suffix('.zip.sha256').write_text(hashlib.sha256(output.read_bytes()).hexdigest()+'\n')
print('Single-PC installer built without database, accounts, media, or collectors.')
