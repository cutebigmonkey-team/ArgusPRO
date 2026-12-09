import copy, json, os, unittest
from live_egress import (FLAG, HEAD, MAX_RECEIPT, QUESTIONS, CostPermit, canonical,
                         candidate_name, content_hash, digest, process, reconcile, seal)
from datetime import datetime,timezone
from unittest.mock import patch
from live_policy import AUTO_FORMAT, automatic_text
NOW=1800000000
MODEL='jev-1.14.0'
CFG={'model':MODEL,'max_request_bytes':8000}
def stamp_at(t):return datetime.fromtimestamp(t,timezone.utc).isoformat()
def fake_result():
 out={}
 for k,q in QUESTIONS.items():
    if q['type']=='noul':out[k]={'type':'noul','noul':0.9}
    else:
        first=next(iter(q['criteria']))
        out[k]={'type':q['type'],'choice':first,'probabilities':{x:int(x==first) for x in q['criteria']},'confidence':0.9}
 return {'model':MODEL,'answers':out,'usage':{'input_tokens':120,'output_tokens':100}}
class Store:
 def __init__(self):self.objects={};self.puts=[];self.policy={};self.head=None;self.catalog={}
 def assert_private(self):pass
 def read_json(self,k):return copy.deepcopy(self.head if k==HEAD else self.catalog if k=='sources.json' else self.policy)
 def put(self,name,raw,mutable):
    assert not mutable
    if name in self.objects and self.objects[name]!=raw:raise ValueError('collision')
    self.objects[name]=raw
    self.puts.append(name)
 def read_bytes(self,name,limit):
    val=self.objects.get(name)
    if val is not None and len(val)>limit:raise ValueError('oversize')
    return val
 def page(self,rows,fresh):
    prev=self.head;idx=prev['last'] if prev else 0
    from assessment_evidence import FORMAT
    data={'previous':prev,'items':rows,'new_keys':[r['id'] for r in rows] if fresh else []}
    if fresh:data['assessment_provenance']={'format':FORMAT,'authored_at':NOW,
       'rows':{r['id']:[NOW-2,NOW-1,content_hash(r)] for r in rows}}
    raw=canonical(data)
    d=digest(raw);self.objects['live-'+d+'.json']=raw
    self.head={'id':'fakeid%08d'%idx,'sha':d,'first':idx+1,'last':idx+len(rows)}
    return self.head
class QueueStub:
 def __init__(self):self.acks=0;self.ok=True
 def complete_verified(self,key,fence,receipt_sha,reader):
    self.acks+=1
    return self.ok and digest(reader('typesafe-receipt-'+receipt_sha+'.json',MAX_RECEIPT))==receipt_sha
class Tests(unittest.TestCase):
 def setUp(self):
    self.a,self.r,self.q=Store(),Store(),QueueStub()
    self.row={'id':'telegram:fixture/42','source_id':'official-fixture','published_at':stamp_at(NOW-2),
              'sample':False,'platform':'telegram','text':'public fixture',
             'source_url':'https://t.me/fixture','url':'https://t.me/fixture/42'}
    p=self.a.page([self.row],True)
    self.a.policy={'publications':{'telegram:fixture/42':{'content_sha256':content_hash(self.row),
           'classification':'public_nonpersonal','approved':True,'reviewer':'fixture',
           'reviewed_at':stamp_at(NOW-30),'expires_at':stamp_at(NOW+30),'text':'approved text'}}}
    self.ticket={'job_key':'b'*64,'fence':1,'policy_sha256':seal(self.a.policy),'model_sha256':seal(CFG),
       'binding':{'format':'argus-typesafe-live-input-v1','post_id':self.row['id'],'source_id':self.row['source_id'],
                   'published_at':NOW-2,'page':p,'proof_head':p,'row_sequence':1,'content_sha256':content_hash(self.row)}}
    self.call_count=0;self.permits=0;self.req=None;self.config=CFG
 def budget(self,t,h,n):
    self.permits+=1
    if self.req is not None:return None
    self.req=h
    return CostPermit(seal(t),h,n)
 def send(self,body):
    self.call_count+=1
    self.assertIn(b'approved text',body)
    return fake_result()
 def runonce(self,**opts):
    d=dict(archive=self.a,receipts=self.r,queue=self.q,policy=self.a.policy,config=self.config,
           reserve_budget_and_latch=self.budget,send_once=self.send,clock=lambda: NOW)
    d.update(opts)
    with patch.dict(os.environ,{FLAG:'1'}):return process(self.ticket,**d)
 def test_deep_bound_job_requires_original_civilian_proof(self):
    from live_selector import MAX_PAGES, MAX_TARGET_PAGES
    self.automatic_fixture('Follow fire safety rules.')
    for i in range(MAX_PAGES):
        self.a.page([{'id':'fixture:later'+str(i)}],False)
    self.assertEqual(self.runonce(send_once=lambda body:fake_result()),'completed')
    self.assertEqual((self.permits, self.q.acks), (1,1))
    self.a.page([{**self.row,'text':'Edited publication.'}],False)
    self.assertEqual(self.runonce(),'not_authorized')
    self.assertEqual(self.permits, 1)
    self.automatic_fixture('Unrecognized material.')
    for i in range(MAX_PAGES):
        self.a.page([{'id':'fixture:later'+str(i)}],False)
    self.assertEqual(self.runonce(),'excerpt_requires_review')
    self.assertEqual(self.permits, 1)
    for i in range(MAX_TARGET_PAGES):
        self.a.page([{'id':'fixture:more'+str(i)}],False)
    self.assertEqual(self.runonce(),'not_authorized')
    self.assertEqual(self.permits, 1)

 def automatic_fixture(self, text):
    self.a = Store()
    self.row['text'] = text
    self.row['public_comments'] = [{'text':'private fixture comment'}]
    head = self.a.page([self.row],True)
    self.ticket['binding'].update(content_sha256=content_hash(self.row),page=head,proof_head=head)
    self.a.policy = {'publications':{}}
    self.config = {**CFG,'automatic_public_excerpts':AUTO_FORMAT}
    self.ticket['model_sha256'] = seal(self.config)
    self.a.catalog = {'sources':[{'id':self.row['source_id'],'platform':'telegram','url':self.row['source_url']}]}
    self.ticket['policy_sha256'] = seal(self.a.policy)
 def test_automatic_excerpt_reaches_only_existing_budgeted_transport(self):
    body = 'Рятувальники ліквідували пожежу. Пожежна безпека важлива для дітей.'
    self.automatic_fixture(body)
    requests = []
    def send(raw):
        requests.append(json.loads(raw))
        return fake_result()
    self.assertEqual(self.runonce(send_once=send), 'completed')
    self.assertEqual(self.permits,1)
    self.assertEqual(requests[0]['state'],body)
    self.assertEqual(set(requests[0]),{'model','state','questions'})
 def test_delayed_assessment_uses_the_same_reservation_and_age_boundary(self):
    self.automatic_fixture('Fire safety education helps prevent injuries.')
    published = self.ticket['binding']['published_at']
    self.assertEqual(self.runonce(clock=lambda: published+7*86400+1), 'not_authorized')
    self.assertEqual(self.permits, 0)
    self.assertEqual(self.runonce(clock=lambda: published+7*86400,
                                 send_once=lambda body: fake_result()), 'completed')
    self.assertEqual(self.permits, 1)
 def test_ambiguous_sensitive_or_unregistered_posts_consume_no_permit(self):
    body = 'Fire crews contained the fire.'
    for tail in (' Call John at noon.', ' Київ.', ' БпЛА біля мосту.', ' 50.42,30.52',
                 ' 0671234567', ' Для службового користування.', ' user@example.com',
                 ' https://example.org', ' Рятувальники не ліквідували пожежу.', ' …'):
        with self.subTest(tail=tail):
            self.automatic_fixture(body+tail)
            self.assertEqual(self.runonce(),'excerpt_requires_review')
    for change in ({'enabled':False}, {'url':'https://t.me/another'}, {'platform':'x'}):
        self.automatic_fixture(body)
        self.a.catalog['sources'][0].update(change)
        self.assertEqual(self.runonce(),'excerpt_requires_review')
    self.assertEqual((self.permits,self.call_count), (0,0))
 def test_closed_public_statements_accept_feed_nonbreaking_spaces(self):
    expected = 'Рятувальники ліквідували пожежу. Пожежна безпека важлива для дітей.'
    for gap in ('\u00a0', '\u202f'):
        self.automatic_fixture(expected.replace(' ',gap))
        self.assertEqual(automatic_text(self.row,self.config),expected)
        for tail in (' Київ.', ' user@example.com', ' 12345', ' Для службового користування.', ' https://example.org', ' \u200b'):
            self.assertIsNone(automatic_text({**self.row,'text':self.row['text']+tail},self.config))
        requests=[]
        self.permits=0
        self.req=None
        self.assertEqual(self.runonce(send_once=lambda body:(requests.append(json.loads(body)) or fake_result())),'completed')
        self.assertEqual(self.permits,1)
        self.assertEqual(requests[0]['state'],expected)
 def test_removed_source_after_reservation_cannot_be_sent(self):
    self.automatic_fixture('Firefighters contained the fire.')
    def reserve(*args):
        permit=self.budget(*args)
        self.a.catalog['sources']=[]
        return permit
    self.assertEqual(self.runonce(reserve_budget_and_latch=reserve),'authority_changed_after_permit_no_send')
    self.assertEqual((self.permits,self.call_count),(1,0))
 def test_individual_rejection_takes_precedence_over_automatic_consent(self):
    self.automatic_fixture('Спасатели потушили пожар.')
    self.a.policy['publications']={self.row['id']:{'approved':False}}
    self.ticket['policy_sha256']=seal(self.a.policy)
    self.assertEqual(self.runonce(),'excerpt_requires_review')
    self.assertEqual(self.permits,0)
 def test_local_policy_is_platform_independent_and_validates_all_text(self):
    self.automatic_fixture('Fire safety education helps prevent injuries.')
    for platform in ('instagram','facebook','x','tiktok','vk','rss','mailru','telegram',
                     'threads','youtube','ok','rutube','whatsapp'):
        self.assertEqual(automatic_text({**self.row,'platform':platform},self.config),self.row['text'])
    for flag in ({'internal':True},{'visibility':'private'},{'source_match':'search_query_only'},
                 {'sample':True},{'text_may_be_truncated':True},{'video_analysis_text':'description'}):
        self.assertIsNone(automatic_text({**self.row,**flag},self.config))
    self.assertIsNone(automatic_text({**self.row,'text':(self.row['text']+' ')*3+'Signed by Oleksandr.'},self.config))
    self.assertIsNone(automatic_text(self.row,{}))
 def test_civilian_event_context_allows_only_contiguous_public_excerpt(self):
    self.automatic_fixture('Participants asked questions. Follow fire safety rules. '
                           'The workshop included a discussion. '
                           'Fire safety education helps prevent injuries. Follow water safety rules.')
    self.assertEqual(automatic_text(self.row,self.config),
                     'Fire safety education helps prevent injuries. Follow water safety rules.')
    for tail in (' That report was incorrect.', ' Call John.', ' БпЛА біля мосту.'):
        self.assertIsNone(automatic_text({**self.row,'text':self.row['text']+tail},self.config))
    for context in ('Учасники ставили запитання.', 'Дети задавали вопросы.'):
        self.assertIsNone(automatic_text({**self.row,'text':context},self.config))
        self.assertEqual(automatic_text({**self.row,'text':context+' Follow water safety rules.'},self.config),
                         'Follow water safety rules.')
 def test_multiline_civic_education_returns_one_exact_paragraph(self):
    guidance = 'Дотримуйтеся правил пожежної безпеки! Не залишайте дітей без нагляду.'
    article = ('Освітяни та рятувальники організували навчання для школярів. '
               'Учні працювали у групах, виконували практичні вправи та ставили запитання.\r\n\r\n'
               'Правила безпеки:\r\n• ' + guidance + '\r\n\r\n'
               'Педагоги та батьки разом обговорили приклади повсякденних ситуацій. '
               'Учасники обмінялися досвідом та отримали інформаційні матеріали.')
    self.automatic_fixture(article)
    for platform in ('rss','telegram','facebook','vk','instagram'):
        with self.subTest(platform=platform):
            self.assertEqual(automatic_text({**self.row,'platform':platform},self.config), guidance)
    # A nonbreaking space is common inside copied-site prose as well as
    # between sentences. Preserve the source typography of the sent excerpt.
    for gap in ('\u00a0', '\u202f', '  '):
        formatted = article.replace(' ', gap)
        self.assertEqual(automatic_text({**self.row,'text':formatted},self.config),
                         guidance.replace(' ',gap))
        for tail in (' Позиції підрозділу.', ' Не виконуйте ці рекомендації.', ' user@example.com'):
            self.assertIsNone(automatic_text({**self.row,'text':formatted+tail},self.config))
    # Plain-text feeds may flatten every paragraph and list marker.
    flat = ' '.join(article.split())
    self.assertEqual(automatic_text({**self.row,'text':flat},self.config), guidance)
    for misleading in ('Не виконуйте ці рекомендації. ', '«', 'Якщо '):
        self.assertIsNone(automatic_text({**self.row,'text':flat.replace(guidance,misleading+guidance)},self.config))
    advisory = 'Обговоріть з дітьми правила безпечної поведінки у побуті.'
    self.assertEqual(automatic_text({**self.row,'text':article.replace(guidance,advisory)},self.config),
                     advisory)
    for unsafe in ('Це повідомлення спростовано.', 'Олена провела заняття.',
                   'Група біля мосту.', 'Позиції підрозділу.', 'Київ.',
                   'Зустріч о 12:30.', 'https://example.org', 'Для службового користування.',
                   'Журналісти цитують:', 'Не виконуйте ці рекомендації.'):
        for body in (unsafe+'\n'+article, article+'\n'+unsafe):
            self.assertIsNone(automatic_text({**self.row,'text':body}, self.config))
    for altered in ('«'+guidance+'»', 'Якщо '+guidance, guidance+' Це помилка.',
                    guidance.replace('!', '?')):
        self.assertIsNone(automatic_text({**self.row,'text':article.replace(guidance,altered)},self.config))
 def test_default_off(self):
    with patch.dict(os.environ,{FLAG:''}):self.assertEqual(process({},archive=None,receipts=None,queue=None,policy=None,config=None),'disabled')
 def test_no_adapter(self):
    self.assertEqual(self.runonce(reserve_budget_and_latch=None),'no_approved_permit_adapter')
    self.assertEqual(self.permits,0)
 def test_closed_no_artifacts(self):
    self.ticket['binding']['content_sha256']='a'*64
    self.assertEqual(self.runonce(),'not_authorized')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(0,0,[]))
 def test_legacy_push_only_page_never_authorizes_model(self):
    ident=self.row['id']
    legacy=canonical({'items':[self.row],'previous':None,'new_keys':[ident],
        'push_provenance':{'version':1,'kind':'live','authored_at':NOW,'live_ids':[ident]}})
    descriptor={**self.a.head,'sha':digest(legacy)}
    self.a.objects['live-'+descriptor['sha']+'.json']=legacy
    self.a.head=descriptor
    self.ticket['binding'].update(page=descriptor,proof_head=descriptor)
    self.assertEqual(self.runonce(),'not_authorized')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(0,0,[]))
 def test_broad_consent_alone_never_authorizes_model(self):
    cfg={**CFG,'public_archive_consent':True}
    self.ticket['model_sha256']=seal(cfg)
    self.assertEqual(self.runonce(config=cfg),'not_authorized')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(0,0,[]))
 def test_changed_policy(self):
    self.a.policy['deployment_version']=1
    self.assertEqual(self.runonce(),'policy_or_model_changed')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(0,0,[]))
 def test_bad_prerequisite(self):
    self.a.page([{**self.row,'text':'Edited publication.'}],False)
    self.assertEqual(self.runonce(),'not_authorized')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(0,0,[]))
 def test_counter_update_keeps_exact_original_text_and_existing_permit(self):
    text='Firefighters contained the fire.'
    self.automatic_fixture(text)
    original_hash=self.ticket['binding']['content_sha256']
    self.a.page([{**self.row,'views':25,'engagement':{'views':25},
                 'observed_at':stamp_at(NOW)}],False)
    requests=[]
    self.assertEqual(self.runonce(send_once=lambda body:(requests.append(json.loads(body)) or fake_result())),
                     'completed')
    self.assertEqual((self.permits,self.q.acks),(1,1))
    self.assertEqual(requests[0]['state'],text)
    self.assertEqual(self.ticket['binding']['content_sha256'],original_hash)
 def test_burn_on_race(self):
    def permit(*args):
        out=self.budget(*args);self.a.page([{**self.row,'id':'telegram:other'}],False);return out
    self.assertEqual(self.runonce(reserve_budget_and_latch=permit),'head_changed_after_permit_no_send')
    self.assertEqual((self.permits,self.call_count,self.r.puts),(1,0,[]))
 def test_ambiguous_reservation(self):
    def lost(*args):
        self.budget(*args);raise TimeoutError('secret-ish fixture')
    self.assertEqual(self.runonce(reserve_budget_and_latch=lost),'permit_unknown_no_send')
    self.assertEqual(self.runonce(),'no_valid_permit')
    self.assertEqual((self.call_count,self.r.puts),(0,[]))
 def test_provider_timeout_never_repeats(self):
    def send(body):
        self.call_count+=1;raise TimeoutError()
    self.assertEqual(self.runonce(send_once=send),'provider_unknown_do_not_retry')
    self.assertEqual(self.runonce(),'no_valid_permit')
    self.assertEqual((self.call_count,self.r.puts),(1,[]))
 def test_complete_and_reconcile(self):
    self.q.ok=False
    self.assertEqual(self.runonce(),'candidate_not_acknowledged_do_not_retry')
    self.q.ok=True
    with patch.dict(os.environ,{FLAG:'1'}):
        self.assertEqual(reconcile(self.ticket,receipts=self.r,queue=self.q,read_durable_reservation=lambda _:self.req),'completed')
    self.assertEqual(self.call_count,1)
    self.assertTrue(all(b'approved text' not in raw for raw in self.r.objects.values()))
 def test_candidate_corrupt_not_acked(self):
    self.q.ok=False
    self.assertEqual(self.runonce(),'candidate_not_acknowledged_do_not_retry')
    name=candidate_name(seal(self.ticket));self.r.objects[name]+=b' '
    self.q.ok=True
    with patch.dict(os.environ,{FLAG:'1'}):
        self.assertEqual(reconcile(self.ticket,receipts=self.r,queue=self.q,read_durable_reservation=lambda _:self.req),'candidate_mismatch_do_not_retry')
    self.assertEqual((self.call_count,self.q.acks),(1,1))
if __name__ == '__main__':
    unittest.main()
