import copy,datetime,unittest
from health import monitor,youtube_status
from intelligence import authorize,transcript,merge_segments,process_batch

NOW=datetime.datetime(2026,11,5,12,tzinfo=datetime.timezone.utc)
CHANNEL='UCabcdefghijklmnopqrstuv'
def video(id='live1234567',ended=False,embed=True):
 return {'id':id,'snippet':{'channelId':CHANNEL,'liveBroadcastContent':'live'},'status':{'embeddable':embed},
  'liveStreamingDetails':{'actualStartTime':'2026-11-05T10:00:00Z',**({'actualEndTime':'2026-11-05T11:00:00Z'} if ended else {})}}
CATALOG={'channels':[{'id':'news','sources':[{'type':'youtube','channelId':CHANNEL}]}]}
class HealthTest(unittest.TestCase):
 def test_completed_and_nonembeddable_are_not_live(self):
  self.assertEqual(youtube_status(video(ended=True),CHANNEL)[0],'OFFLINE')
  self.assertEqual(youtube_status(video(embed=False),CHANNEL)[0],'RESTRICTED')
  self.assertEqual(youtube_status(video(),'wrong')[0],'UNKNOWN')
 def test_ended_session_is_replaced_only_with_verified_official_live(self):
  calls=[];reservations=[]
  def api(method,**kw):
   calls.append((method,kw))
   if method=='search':return {'items':[{'id':{'videoId':'newlive1234'}}]}
   return {'items':[video(kw['id'],ended=kw['id']=='oldlive1234')]}
  result,state=monitor(CATALOG,{'videos':{'news':'oldlive1234'}},api,NOW,reserve=lambda s:reservations.append(copy.deepcopy(s)))
  self.assertEqual(result['channels'][0]['videoId'],'newlive1234')
  self.assertEqual(calls[1][1]['eventType'],'live');self.assertEqual(calls[1][1]['channelId'],CHANNEL)
  self.assertEqual(state['units'],102);self.assertEqual(reservations[1]['searches'],1)
 def test_quota_and_missing_key_are_explicit(self):
  result,_=monitor(CATALOG,{},None,NOW);self.assertEqual(result['channels'][0]['status'],'UNKNOWN')
  state={'quotaDay':'2026-11-05','searches':80,'units':8000}
  result,state=monitor(CATALOG,state,lambda *a,**k:self.fail('must not search'),NOW)
  self.assertEqual(result['channels'][0]['status'],'UNKNOWN')
 def test_recording_cannot_become_live_even_after_search(self):
  def api(method,**kw):
   return {'items':[{'id':{'videoId':'recording11'}}]} if method=='search' else {'items':[video('recording11',ended=True)]}
  result,state=monitor(CATALOG,{},api,NOW)
  self.assertNotIn('videoId',result['channels'][0]);self.assertEqual(state['videos'],{})
 def test_quota_reserved_before_failed_search(self):
  reservations=[]
  def fail(*a,**k):raise RuntimeError('network')
  with self.assertRaises(RuntimeError):monitor(CATALOG,{},fail,NOW,lambda s:reservations.append(copy.deepcopy(s)))
  self.assertEqual(reservations[-1]['searches'],1);self.assertEqual(reservations[-1]['units'],100)

class IntelligenceTest(unittest.TestCase):
 def setUp(self):
  self.channel={'id':'news','officialUrl':'https://example.org/live','processingAllowed':True}
  self.grant={'channelId':'news','modes':['captions'],'evidenceUrl':'https://example.org/license','expiresAt':'2099-01-01T00:00:00Z'}
 def test_embed_permission_is_not_processing_permission(self):
  with self.assertRaises(PermissionError):authorize({**self.channel,'processingAllowed':False},self.grant,'captions',NOW)
  with self.assertRaises(PermissionError):authorize(self.channel,self.grant,'audio',NOW)
 def test_cross_channel_dedup_preserves_sources(self):
  a=transcript(self.channel,self.grant,'ДСНС повідомляє про пожежу','2026-11-05T12:00:00Z')
  b={**a,'id':'other','channelId':'second','sourceUrl':'https://second.example/live'}
  rows=merge_segments([], [a,b]);self.assertEqual(len(rows),1);self.assertEqual(len(rows[0]['attributions']),2)
 def test_translation_search_and_analytics(self):
  result,posts=process_batch({'channels':[self.channel]},{'news':self.grant},
   [{'channelId':'news','text':'Fire rescue','timestamp':'2026-11-05T12:00:00Z','language':'en'}],translator=lambda *a:'ДСНС ліквідує пожежу')
  self.assertTrue(posts);self.assertEqual(result['items'][0]['translationStatus'],'translated')
  self.assertEqual(posts[0]['origin'],'general')
if __name__=='__main__':unittest.main()
