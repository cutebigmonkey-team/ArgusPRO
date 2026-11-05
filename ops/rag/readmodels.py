"""Read existing verified comments and TypeSafe products without changing them."""
import hashlib,json,re
from index import digest

def enrich(store,snapshot):
    items={r['id']:dict(r) for r in snapshot['items']}
    comment_catalog=store.read_json('comments-catalog.json')
    count=0
    if comment_catalog:
        if comment_catalog.get('format')!='argus-comments-catalog-v1':raise ValueError('invalid_comment_catalog')
        seen=set()
        for page in comment_catalog.get('pages',[]):
            sha=page.get('sha256','');size=page.get('size')
            if not re.fullmatch('[a-f0-9]{64}',sha) or type(size) is not int or not 0<size<=4*1024**2:raise ValueError('invalid_comment_page')
            raw=store.read_bytes('comments-'+sha+'.json',size)
            if raw is None or len(raw)!=size or hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('comment_checksum')
            value=json.loads(raw)
            if value.get('format')!='argus-comments-page-v1' or len(value.get('items',[]))!=page.get('count'):raise ValueError('comment_count')
            for comment in value['items']:
                if comment['id'] in seen:raise ValueError('duplicate_comment')
                seen.add(comment['id'])
                parent=items.get(comment.get('post_id'))
                if parent is None:continue # Never detach comments from parent ACLs.
                if comment.get('platform')!=parent.get('platform'):raise ValueError('comment_parent_mismatch')
                parent.setdefault('_rag_comments',[]).append(comment);count+=1
    pointer=store.read_json('typesafe-catalog.json');assessed=0
    if pointer:
        sha=pointer.get('sha256','')
        if pointer.get('format')!='argus-typesafe-catalog-v1' or not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('invalid_assessment_catalog')
        raw=store.read_bytes('typesafe-'+sha+'.json',20*1024**2)
        if raw is None or hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('assessment_checksum')
        product=json.loads(raw)
        if product.get('format')!='argus-typesafe-v1':raise ValueError('invalid_assessment_product')
        for original in snapshot['items']:
            row=product.get('assessments',{}).get(original['id'])
            if row and row.get('status')=='completed' and row.get('version')=='argus-dsns-v1' and row.get('content_sha256')==digest(original):
                sentiment=row.get('assessments',{}).get('sentiment',{}).get('value')
                if sentiment in ('positive','negative','neutral','not_applicable'):
                    items[original['id']]['_rag_sentiment']=sentiment;assessed+=1
    return {**snapshot,'items':list(items.values()),'_rag_readmodels':{'comments':count,'assessed_posts':assessed,
            'comment_revision':(comment_catalog or {}).get('revision'),'typesafe_sha256':(pointer or {}).get('sha256')}}
