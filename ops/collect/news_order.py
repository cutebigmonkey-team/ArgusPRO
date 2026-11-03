"""Earliest confirmed publication at a source since its last successful live check."""
from datetime import timedelta
from source_health import instant


def pending_news(items,live,when):
    cutoff=when-timedelta(hours=48)
    signals={}
    for post in items:
        sid=post.get('source_id')
        if not sid or post.get('sample') or not post.get('published_at') or post.get('published_at_is_estimated'):
            continue
        stamp=instant(post['published_at'])
        if not cutoff<=stamp<=when:continue
        checked=live.get(sid,{})
        if checked.get('url')==post.get('source_url') and checked.get('last_success_at') and stamp<=instant(checked['last_success_at']):
            continue
        key=(stamp,post['id'])
        if sid not in signals or key<signals[sid][0]:
            signals[sid]=(key,{'url':post.get('source_url'),'post_id':post['id'],'published_at':stamp.isoformat()})
    return {sid:row for sid,(_,row) in signals.items()}
