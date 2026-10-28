"""Package public shell assets only, never any database, media, key or fixture."""
from pathlib import Path
import shutil
import zipfile

root = Path(__file__).resolve().parents[1]
web = root / 'frontend' / 'web'
output = root / 'build-archive-shell'
output.mkdir(exist_ok=True)
assert (web / 'app.wasm').read_bytes()[:4] == b'\0asm'
with zipfile.ZipFile(output / 'shell.zip', 'w', zipfile.ZIP_DEFLATED) as bundle:
    for name in ('index.html', 'app.js', 'app.wasm', 'styles.css', 'archive.js', 'archive.css', 'bootstrap.js'):
        bundle.write(web / name, name)
print('Public shell only: build-archive-shell/shell.zip')
