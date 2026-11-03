"""One-off cloud readback of the 530 Instagram sources added alongside alishamisha."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from zoneinfo import ZoneInfo

from drive_store import from_environment
from publish import load_snapshot
from catalog_scope import cooling_hosts, history_batch
from source_health import EMPTY, LIMITED, SKIPPED, instant

REVISION = '4870cd1f2b286d637806201e6fe772e2c7acc17e'
PARTS = 10
KYIV = ZoneInfo('Europe/Kyiv')


def sources_at(ref):
    data = subprocess.check_output(['git', 'show', ref + ':ops/collect/sources.json'])
    return json.loads(data)['sources']


def targets():
    old = {row['id'] for row in sources_at(REVISION + '^')}
    rows = [s for s in sources_at(REVISION) if s['id'] not in old
            and s['platform'] == 'instagram' and s['url'] != 'https://www.instagram.com/alishamisha']
    if len(rows) != 530 or len({s['url'] for s in rows}) != 530:
        raise ValueError('Unexpected cohort')
    return sorted(rows, key=lambda s: s['url'])


def checks(state, source):
    entries = [state.get(k, {}).get(source['id'], {}) for k in ('incremental_polling','history_polling','polling')]
    return [c for c in entries if c.get('url') == source['url'] and c.get('last_checked_at')]


def plan(store, part):
    rows = targets()[part::PARTS]
    registry = store.read_json('sources.json')
    live = {s['id']:s for s in registry['sources']}
    state = json.loads(Path('registry/cursors.json').read_bytes())
    now = datetime.now(timezone.utc)
    cooling = 'instagram' in cooling_hosts(registry, state, now)
    enabled = any(s['platform'] == 'instagram' and s['enabled']
                  for s in json.loads(Path('registry/collectors.json').read_bytes())['collectors'])
    eligible = [live[s['id']] for s in rows if s['id'] in live and live[s['id']]['url'] == s['url']
                and live[s['id']].get('enabled', True) and not checks(state,s)]
    selected = history_batch({'sources':eligible},state,{'instagram'},now,per_platform=len(rows))['sources'] if enabled and not cooling else []
    Path('registry/sources.json').write_text(json.dumps({'sources':selected,'provenance':REVISION}))
    print(f'Part {part} / {len(rows)} profiles / {len(selected)} to read / host cooldown {cooling}',flush=True)


def local_time(value):
    return instant(value).astimezone(KYIV).strftime('%d.%m.%Y %H:%M:%S') if value else '—'


def report(store):
    rows = targets()
    ids = {s['id'] for s in rows}
    pointer = store.read_json('catalog.json')
    snapshot = load_snapshot(store, pointer)
    state = store.read_json('collection-cursors.json')
    registry = store.read_json('sources.json')
    cooling = 'instagram' in cooling_hosts(registry, state, datetime.now(timezone.utc))
    archive = defaultdict(dict)
    for post in snapshot['items']:
        if post.get('source_id') in ids and not post.get('sample') and post.get('platform')=='instagram' and post.get('origin')=='general':
            archive[post['source_id']][post['id']] = post
    reported = {r['source_id']:r for file in Path('results').glob('**/report.json')
                for r in json.loads(file.read_bytes())['sources'] if r['source_id'] in ids}
    groups = ['Є дописи в архіві','Помилка збору без дописів','Перевірено без дописів','Відкладено','Немає завершеної перевірки']
    now = datetime.now(timezone.utc).isoformat()
    records = []
    for source in rows:
        sid = source['id']
        entries = checks(state, source)
        run = reported.get(sid, {})
        last = max(entries,key=lambda c:instant(c['last_checked_at']), default={})
        status, stamp = last.get('collector_status'), last.get('last_checked_at')
        if run.get('checked_at') and (not stamp or instant(run['checked_at']) > instant(stamp)) and run.get('status') not in SKIPPED:
            status,stamp = run['status'],run['checked_at']
        posts = archive[sid]
        example = max(posts.values(),key=lambda p:p.get('published_at') or '',default={}).get('url')
        if posts: group = 0
        elif status: group = 2 if status in EMPTY or status=='ok' else 1
        elif run.get('status') in SKIPPED or cooling: group = 3
        else: group = 4
        reason = status or run.get('status') or ('host_cooldown' if cooling else None)
        records.append(dict(name=source['name'],url=source['url'],group=groups[group],count=len(posts),
                            status=reason,last=stamp,example=example))
    counts = Counter(r['group'] for r in records)
    total = sum(r['count'] for r in records)
    summary = ['# Instagram · 530 профілів', '', f"Звірено {local_time(now)} за Києвом. Знімок архіву від {local_time(pointer['updated_at'])}.",
               f"Знайдено {total} унікальних записів за ID. Аліна Михайлова виключена з цієї вибірки.",'']
    summary += [f"- {group} — {counts[group]}" for group in groups]
    summary += ['', 'Статус стосується останньої відомої спроби. Наявність дописів визначено за збереженими записами з ID відповідного профілю.']
    lines = list(summary)
    for group in groups:
        subset = sorted((r for r in records if r['group']==group),key=lambda r:r['name'].casefold())
        if not subset: continue
        lines += ['',f'## {group} ({len(subset)})','','| Профіль | Дописів | Статус | Перевірка, Київ | Приклад |','|---|---:|---|---|---|']
        for r in subset:
            name = r['name'].replace('|','\\|')
            example = f"[Допис]({r['example']})" if r['example'] else '—'
            lines.append(f"| [{name}]({r['url']}) · @{r['url'].rsplit('/',1)[1]} | {r['count']} | {r['status'] or '—'} | {local_time(r['last'])} | {example} |")
    output = '\n'.join(lines)+'\n'
    Path('instagram-530.md').write_text(output,encoding='utf-8')
    Path('instagram-530.json').write_text(json.dumps({'checked_at':now,'snapshot_at':pointer['updated_at'],'counts':dict(counts),'posts':total,'rows':records},ensure_ascii=False),encoding='utf-8')
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as stream: stream.write(output)
    print('\n'.join(summary),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--part',type=int,choices=range(PARTS))
    args=parser.parse_args()
    store=from_environment()
    store.assert_private()
    if args.part is None: report(store)
    else: plan(store,args.part)

