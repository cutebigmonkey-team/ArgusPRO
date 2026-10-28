"""Export successful demo evidence using the existing validated package contract."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'ops' / 'local-storage'))
from storage import pack, digest  # noqa: E402


def create(root):
    root = Path(root)
    reports = {tool: json.loads((root / 'reports' / tool / 'result.json').read_text())
               for tool in ('yt-dlp', 'archivebox', 'sherlock')}
    if any(r['status'] != 'passed' for r in reports.values()):
        raise ValueError('All three acceptance probes must pass before publishing a package')
    export = root / 'export'
    media = export / 'media'
    media.mkdir(parents=True, exist_ok=True)
    posts = []
    for tool, report in reports.items():
        paths = [p for p in (root / 'evidence' / tool).rglob('*') if p.is_file() and not p.is_symlink()]
        paths.append(root / 'reports' / tool / 'result.json')
        files = []
        for path in paths:
            sha = digest(path)
            shutil.copyfile(path, media / sha)
            files.append({'sha256': sha, 'name': path.relative_to(root).as_posix()})
        url = report['validation']['source_url']
        posts.append({'canonical_key': 'tool-demo:' + tool + ':' + hashlib.sha256(url.encode()).hexdigest(),
                      'platform': 'tool-demo', 'post_url': url,
                      'text': f'Public acceptance test: {tool}. Not a production source or verified identity.',
                      'observed_at': report['observed_at'], 'media': sorted({f['sha256'] for f in files}),
                      'scope': 'public_acceptance_test', 'tool': tool, 'active_source': False,
                      'evidence_files': files, 'validation': report['validation']})
    posts_path = export / 'posts.jsonl'
    posts_path.write_text(''.join(json.dumps(p, ensure_ascii=False) + '\n' for p in posts), encoding='utf-8')
    # sample=True is an explicit import opt-in, although the captures are real public examples.
    return pack(posts_path, media, export / 'package.zip', sample=True)


if __name__ == '__main__':
    print(create(REPO / 'build-tool-smoke'))
