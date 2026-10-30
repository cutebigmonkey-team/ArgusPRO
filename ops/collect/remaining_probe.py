"""Bounded live verification on enabled sources from the actual Argus catalog."""
import asyncio
import collections
import json
import os
from pathlib import Path
import time
from remaining_social import collect, require_cloud
from run import now, source_valid


async def main():
    require_cloud()
    root = Path('collection/remaining-probe'); root.mkdir(parents=True, exist_ok=True)
    catalog = json.loads(Path('ops/collect/sources.json').read_text(encoding='utf-8'))
    from registry import validate
    registry = validate(json.loads(Path('registry/collectors.json').read_text()))
    disabled = {c['platform'] for c in registry['collectors'] if not c['enabled']}
    records, posts = [], {}
    for platform in ('facebook','instagram','vk','ok'):
        if platform in disabled:
            continue
        selected = [s for s in catalog['sources'] if s['platform']==platform and s.get('enabled',True) and source_valid(s)][:3]
        for source in selected:
            start = time.monotonic()
            items, attempts = await collect(source, 5)
            for item in items:
                posts[item['canonical_key']] = item
            record = {'source_id':source['id'], 'url':source['url'], 'platform':platform,
                      'posts':len(items), 'status':attempts[-1]['status'], 'attempts':attempts,
                      'seconds':round(time.monotonic()-start,2)}
            records.append(record)
            print(json.dumps(record), flush=True)
            if record['status'] in ('http_429','challenge_required'):
                break
            await asyncio.sleep(2)
    report = {'run_id':os.environ['GITHUB_RUN_ID'], 'updated_at':now(), 'sources':records,
              'total_posts':len(posts), 'outcomes':dict(collections.Counter(r['status'] for r in records))}
    (root/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (root/'posts.jsonl').write_text(''.join(json.dumps(p,ensure_ascii=False)+'\n' for p in posts.values()),encoding='utf-8')
    import sys
    sys.path.insert(0,str(Path('ops/local-storage').resolve()))
    from storage import pack
    (root/'media').mkdir(exist_ok=True)
    pack(root/'posts.jsonl',root/'media',root/'package.zip')


if __name__ == '__main__':
    asyncio.run(main())
