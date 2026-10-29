"""Readable per-platform Drive views, rebuilt from the deduplicated catalog."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from drive_store import DriveStore, from_environment
from publish import load_snapshot, now

def render_posts(items):
    chunks=['ARGUS — зібрані публікації\nМедіа в цьому запуску збережено як посилання на оригінали.\n']
    for item in items:
        chunks.append('\n'.join([item.get('published_at') or 'Дата не вказана',item.get('source_name',''),
            'Публічна картка: текст може бути скорочений платформою.' if item.get('text_may_be_truncated') else '',
            item['url'],item['text'],*item.get('media_urls',[]),'\n'+'─'*50]))
    return '\n\n'.join(chunks).encode('utf-8')

def write_views(stores, items, report):
    output={}
    for platform, store in stores.items():
        store.assert_private()
        posts=sorted((p for p in items if p['platform']==platform and not p.get('sample')),
                     key=lambda p:(p.get('published_at') or p['observed_at'],p['id']),reverse=True)
        summary=next((p for p in report['platforms'] if p['platform']==platform),{'platform':platform,'status':'not_run'})
        records=[s for s in report['sources'] if s['platform']==platform]
        store.json('posts.json',{'posts':posts},mutable=True)
        store.put('posts.txt',render_posts(posts),mutable=True)
        store.json('collection-report.json',{'updated_at':report['updated_at'],'run_id':report['run_id'],
                   'summary':summary,'sources':records},mutable=True)
        text=['ARGUS — результат збору',report['updated_at'],f'Публікацій у папці: {len(posts)}',
              f"Статус: {summary.get('status')}",f"Відкладених джерел: {summary.get('deferred',0)}",'']
        text += [f"{r['name']} — {r['status']} — постів: {r['posts']}\n{r['url']}" for r in records]
        if summary.get('status')=='no_sources': text.append('У доступному каталозі немає адрес для цієї платформи.')
        store.put('status.txt','\n'.join(text).encode('utf-8'),mutable=True)
        output[platform]=len(posts)
    return output

def main():
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted':
        raise RuntimeError('Publication requires GitHub-hosted Actions')
    parser=argparse.ArgumentParser();parser.add_argument('--input',required=True);args=parser.parse_args()
    root=from_environment();root.assert_private()
    mapping=json.loads(Path('ops/collect/platform-folders.json').read_text(encoding='utf-8'))
    if mapping['root']!=root.root: raise ValueError('Root mismatch')
    stores={}
    for key,folder in mapping['platforms'].items():
        info=root.service.files().get(fileId=folder['folder_id'],fields='parents,name').execute(num_retries=3)
        if root.root not in info.get('parents',[]) or info.get('name')!=folder['name']: raise ValueError('Unexpected platform folder')
        stores[key]=DriveStore(root.service,folder['folder_id'])
    directory=Path(args.input);report=json.loads((directory/'report.json').read_text(encoding='utf-8'))
    items=load_snapshot(root)['items']
    counts=write_views(stores,items,report)
    root.json('sources.json',json.loads((directory/'sources.json').read_text(encoding='utf-8')),mutable=True)
    root.json('collection-report-'+report['run_id']+'.json',report,mutable=True)
    root.json('monitor.json',{'format':'argus-monitor-v1','updated_at':now(),'run_id':report['run_id'],
        'repository':'cutebigmonkey-team/ArgusPRO','state':'partial' if any(p['status']!='collected' or p.get('deferred') or any(k!='ok' for k in p.get('results',{})) for p in report['platforms']) else 'passed',
        'stages':[{'tool':p['platform'],'status':p['status'],'observed_at':report['updated_at'],
                   'posts':p['posts'],'results':p['results'],'metrics':[]} for p in report['platforms']]},mutable=True)
    print(json.dumps({'private_platform_post_counts':counts}))

if __name__=='__main__':
    try: main()
    except Exception as error:
        print('Platform view publication failed:',type(error).__name__)
        raise SystemExit(1)
