/** Private archive-to-outbox bridge. No external caller, sender, or cron is bound here. */
import {DriveReader} from './drive.mjs';
import {stageArchivePush,journalCursor} from './push-journal.mjs';
import {D1PushStore,validPushPostId} from './push-store.mjs';

const FILE=/^[A-Za-z0-9_-]{10,200}$/;
const SHA=/^[a-f0-9]{64}$/;
const KINDS=new Set(['live','history','pre_activation']);
const META=8192;
// 2 external requests (name and bytes) per page plus folder, HEAD and OAuth.
// Cap normal archive reads independently of retries and the D1 calls.
const ARCHIVE_PAGE_REQUESTS=16;
const DECODER=new TextDecoder('utf-8',{fatal:true});
function fail(code){throw new Error(code);}

function writerReceipt({packageId,sha,page}){
  const v=page?.push_provenance;
  if(!v || typeof v!=='object'||Object.keys(v).sort().join(',')!=='authored_at,kind,live_ids,version'||
     v.version!==1||!KINDS.has(v.kind)||!Array.isArray(v.live_ids)||v.live_ids.length>320||
     (v.kind!=='live'&&v.live_ids.length)|| (v.kind==='live'&&(!Number.isSafeInteger(v.authored_at)||v.authored_at<0)))
    fail('push_drive_unknown_provenance');
  const pageIds=new Set(page.items.map(row=>row.id));
  const first=new Set(page.new_keys), live=new Set(v.live_ids);
  if(live.size!==v.live_ids.length || v.live_ids.some(id=>!validPushPostId(id)||!pageIds.has(id)||!first.has(id)))
    fail('push_drive_invalid_live_ids');
  // The phase's actual verification is ancestry plus current HEAD and SHA;
  // writer's deterministic time anchors freshness only, never replaces source date.
  return {packageId,sha,kind:v.kind,verifiedAt:v.authored_at,liveIds:v.live_ids};
}

export async function stagePrivateDrivePushFromEnv(env,{clock}={}){
  if(env.ARGUS_PUSH_ARCHIVE_STAGING!=='1')return {status:'disabled',pages:0};
  const folder=env.ARGUS_PUSH_ARCHIVE_FOLDER_ID;
  if(!env.AUTH_DB||typeof folder!=='string'||!FILE.test(folder)||folder!==env.ARGUS_DRIVE_FOLDER_ID)
    fail('push_drive_wrong_scope');
  let oauth;
  try {oauth=JSON.parse(env.ARGUS_DRIVE_OAUTH||'');} catch {fail('push_drive_auth_unavailable');}
  if(!['client_id','client_secret','refresh_token'].every(k=>typeof oauth?.[k]==='string'&&oauth[k]))
    fail('push_drive_auth_unavailable');
  const store=new D1PushStore(env.AUTH_DB), drive=new DriveReader({oauth,folderId:folder});
  const prior=await store.cursor();
  const baseline=env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA;
  if(prior===null&&(typeof baseline!=='string'||!SHA.test(baseline)))fail('push_drive_baseline_required');

  await drive.assertFolder();
  let downloads=0;
  async function namedBytes(name,limit,expectedId){
    const file=await drive.named(name,META);
    if(!file || typeof file.id!=='string'||!FILE.test(file.id)||file.name!==name||file.mimeType!=='application/json'||
       (expectedId!==undefined&&file.id!==expectedId))fail('push_drive_file_scope');
    return (await drive.media(file.id,limit,{bounded:true})).bytes;
  }
  return stageArchivePush({
    store:{cursor:async()=>prior,baseline:value=>store.baseline(value),
      stagePage:(page,at)=>store.stagePage(page,at)},clock,
    async readHead(){
      const data=await namedBytes('live-feed.json',META);
      let head;
      try {head=JSON.parse(DECODER.decode(data));}
      catch{fail('push_drive_invalid_head');}
      if(head===null||!journalCursor(head))fail('push_drive_invalid_head');
      if(prior===null&&head.sha!==baseline)fail('push_drive_baseline_mismatch');
      return head;
    },
    async readPage(id,limit,descriptor){
      if(++downloads>ARCHIVE_PAGE_REQUESTS)fail('push_drive_request_budget');
      return namedBytes(`live-${descriptor.sha}.json`,limit,id);
    },
    readReceipt:writerReceipt,
  });
}
