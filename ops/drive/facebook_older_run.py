"""Freeze the Facebook pilot cohort, then publish and verify strictly earlier posts."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile

from drive_store import DriveStore,from_environment
from publish import load_snapshot,publish
from platform_views import render_posts
from verify_collection import verify_posts
from facebook_coverage import qualified

COLLECT=Path(__file__).resolve().parents[1]/'collect'
sys.path.insert(0,str(COLLECT))
from browser_public import facebook_owned
from facebook_older import candidate,strictly_older
from cloud_social import require_cloud
from registry import validate
from storage import pack

BASELINE='41412547663'


def prepare(store,phase,pilot):
    registry=validate(json.loads(Path('registry/collectors.json').read_text()))
    if not any(c['platform']=='facebook' and c['enabled'] for c in registry['collectors']):
        raise ValueError('facebook_disabled_in_registry')
    catalog=json.loads((COLLECT/'sources.json').read_text())['sources']
    sources=[s for s in catalog if s['platform']=='facebook' and s.get('enabled',True)]
    report=store.read_json('collection-report-'+BASELINE+'.json')
    by_id={s['source_id']:s for s in report['sources']}
    if len(sources)!=225 or {s['id'] for s in sources}!=set(by_id):
        raise ValueError('catalog_does_not_match_verified_baseline')
    if phase=='all':
        if not pilot.isdigit():
            raise ValueError('pilot_run_required')
        gate=store.read_json('facebook-older-gate-'+pilot+'.json')
        if not gate or gate['phase']!='pilot' or gate['baseline']!=BASELINE or gate['sources']!=107 or not gate['passed']:
            raise ValueError('pilot_did_not_verify_older_posts')
        plan=store.read_json('facebook-older-input-'+pilot+'.json')
        if not plan or plan['baseline']!=BASELINE or len(plan['anchors'])!=107:
            raise ValueError('missing_frozen_pilot_plan')
    else:
        saved=load_snapshot(store)['items']
        fb={p['id']:p for p in saved if p['platform']=='facebook' and not p.get('sample')}
        anchors={}
        for sid,s in by_id.items():
            if s['posts']==1:
                key,=s['canonical_keys']
                if not s['latest_published_at'] or key not in fb:
                    raise ValueError('missing_anchor')
                anchors[sid]={'key':key,'date':s['latest_published_at'],'story_id':fb[key].get('facebook_story_id'),'basis':'verified_run_'+BASELINE}
        if len(anchors)!=107:
            raise ValueError('pilot_cohort_changed')
        seeds={};cross={}
        linked={u for p in saved for u in p.get('outbound_social_links',[]) if candidate(u)}
        for s in sources:
            seeds[s['id']]=list(dict.fromkeys(p['url'] for p in fb.values() if candidate(p['url']) and
                (facebook_owned(s,{},p['url']) or p.get('source_name')==s['name'])))
            cross[s['id']]=sorted(u for u in linked if facebook_owned(s,{},u))
        plan={'baseline':BASELINE,'known':sorted(fb),'known_native':sorted({p['facebook_story_id'] for p in fb.values() if p.get('facebook_story_id')}),
              'qualified_before':sorted(k for k,p in fb.items() if qualified(p)), 'seeds':seeds,'crosslinks':cross,'anchors':anchors}
    citations=json.loads(Path('public-citations.json').read_text())
    plan['citations']={s['id']:[u for u in citations if facebook_owned(s,{},u)] for s in sources}
    plan['citation_pages']=citations
    plan.update(phase=phase,sources=[s for s in sources if phase=='all' or s['id'] in plan['anchors']])
    Path('input').mkdir(exist_ok=True)
    Path('input/plan.json').write_text(json.dumps(plan,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'phase':phase,'sources':len(plan['sources']),'anchors':len(plan['anchors'])}))


def finish(store,run):
    plan=json.loads(Path('input/plan.json').read_text())
    expected={s['id']:s for s in plan['sources']}
    records={};posts={};members={}
    for path in sorted(Path('parts').glob('*/part.json')):
        part=json.loads(path.read_text())
        if part['phase']!=plan['phase'] or part['baseline']!=BASELINE:
            raise ValueError('wrong_part')
        rows={p['canonical_key']:p for p in part['posts']}
        reported=set()
        for s in part['sources']:
            sid=s['id']
            if sid not in expected or sid in records or expected[sid]['url']!=s['url']:
                raise ValueError('unexpected_source')
            if sid in plan['anchors'] and s['anchor']!=plan['anchors'][sid]:
                raise ValueError('changed_comparator')
            records[sid]=s
            members[sid]=set()
            for key in s['accepted']:
                row=rows[key]
                if not strictly_older(row,s['anchor']) or row['platform']!='facebook' or candidate(row['post_url'])['canonical_key']!=key:
                    raise ValueError('unverified_older_record')
                native=row.get('facebook_story_id') or key
                members[sid].add(native)
                reported.add(key)
                prev=posts.get(native)
                if prev is None or (qualified(row),row['observed_at'])>(qualified(prev),prev['observed_at']):
                    posts[native]=row
        if set(rows)!=reported:
            raise ValueError('unexpected_posts_in_part')
    if records.keys()!=expected.keys():
        raise ValueError('incomplete_source_coverage')
    by_key={p['canonical_key']:p for p in posts.values()}
    if len(by_key)!=len(posts):
        raise ValueError('story_identity_conflict')
    if by_key:
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);(tmp/'media').mkdir()
            (tmp/'posts.jsonl').write_text(''.join(json.dumps(p,ensure_ascii=False)+'\n' for p in by_key.values()),encoding='utf-8')
            pack(tmp/'posts.jsonl',tmp/'media',tmp/'posts.zip')
            publish(store,tmp/'posts.zip')
            if publish(store,tmp/'posts.zip')['status']!='already_imported':
                raise ValueError('package_replay_failed')
    snapshot=load_snapshot(store)
    checked=verify_posts(by_key,snapshot)
    # Keep the normal Facebook posts view current without replacing the daily feed status.
    mapping=json.loads((COLLECT/'platform-folders.json').read_text())
    if mapping['root']!=store.root:raise ValueError('wrong_archive_root')
    folder=DriveStore(store.service,mapping['platforms']['facebook']['folder_id']);folder.assert_private()
    if by_key:
        items=sorted((p for p in snapshot['items'] if p['platform']=='facebook' and not p.get('sample')),
                     key=lambda p:(p.get('published_at') or p['observed_at'],p['id']),reverse=True)
        folder.json('posts.json',{'posts':items},mutable=True)
        folder.put('posts.txt',render_posts(items),mutable=True)
        if folder.read_json('posts.json')['posts']!=items:raise ValueError('facebook_view_readback_failed')
    good=[p for p in posts.values() if qualified(p)]
    independent=[p for p in good if p['facebook_older_method']!='archive_permalink']
    enriched=[p for p in good if p['canonical_key'] not in plan['qualified_before']]
    gate={'baseline':BASELINE,'run':run,'phase':plan['phase'],'sources':len(records),'older_posts':len(posts),
          'sources_with_older':sum(bool(v) for v in members.values()),'full_text_with_date':len(good),
          'sources_with_full':sum(any(qualified(posts[k]) for k in v) for v in members.values()),
          'new_to_archive_full':sum(not p['facebook_known_before'] for p in good),
          'newly_qualified_full':len(enriched),'independently_discovered_full':len(independent),
          'methods_full':dict(Counter(p['facebook_older_method'] for p in good)),
          'passed':bool(independent or enriched),'readback':checked}
    lines=[f"ARGUS · Старіші дописи Facebook · запуск {run}",f"Контрольний запуск {BASELINE}",
           f"Перевірено джерел — {len(records)}. Старіших дописів — {len(posts)}. З повним текстом і датою — {len(good)}.",
           f"Нових для архіву серед повних — {gate['new_to_archive_full']}.",'']
    for sid,s in sorted(records.items(),key=lambda x:x[1]['url']):
        group=[posts[k] for k in members[sid]]
        lines.extend([s['name'],s['url'],f"Старіших — {len(group)}. Повних із датою — {sum(qualified(p) for p in group)}.",
                      'Контрольний допис — '+(s['anchor']['key']+' · '+s['anchor']['date'] if s['anchor'] else 'дату не підтверджено'),
                      'Етапи — '+json.dumps(s['stages'],ensure_ascii=False),
                      'Прямі перевірки — '+json.dumps(dict(Counter(i['status'] for i in s['reads'])),ensure_ascii=False)])
        for p in sorted(group,key=lambda p:p['published_at'],reverse=True):
            lines.append(f"{p['published_at']} · {p['post_url']} · {p['facebook_older_method']} · "+('повний текст' if qualified(p) else 'неповний запис'))
        lines.append('')
    gate['report_file_id']=folder.put('facebook-older-'+run+'.txt','\n'.join(lines).encode('utf-8'))
    if plan['phase']=='pilot':
        store.json('facebook-older-input-'+run+'.json',plan)
    store.json('facebook-older-gate-'+run+'.json',gate)
    if store.read_json('facebook-older-gate-'+run+'.json')!=gate:raise ValueError('gate_readback_failed')
    Path('verified').mkdir(exist_ok=True)
    Path('verified/report.json').write_text(json.dumps({'summary':gate,'sources':records},ensure_ascii=False),encoding='utf-8')
    print(json.dumps(gate))


if __name__=='__main__':
    require_cloud();p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','finish']);p.add_argument('--phase',choices=['pilot','all'],default='pilot');p.add_argument('--pilot',default='')
    a=p.parse_args();store=from_environment();store.assert_private()
    if a.action=='prepare':prepare(store,a.phase,a.pilot)
    else:finish(store,os.environ['GITHUB_RUN_ID'])
