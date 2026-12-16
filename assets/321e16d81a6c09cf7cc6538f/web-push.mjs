// Device Web Push is separate from the foreground notification preferences.
// Never prompt until the authenticated server reports both VAPID and a sender.
export function decodeApplicationKey(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{87}$/.test(value)) return null;
  try {
    const bytes = Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')+'='), c=>c.charCodeAt(0));
    return bytes.length===65&&bytes[0]===4 ? bytes : null;
  } catch { return null; }
}

export function createDevicePush(api, env=globalThis) {
  let epoch=0, state='idle', subscription=null, manager=null, applicationServerKey=null, pending=false;
  const serviceWorker=()=>env.navigator?.serviceWorker;
  const permission=()=>env.Notification?.permission;
  const standalone=()=>env.navigator?.standalone===true || env.matchMedia?.('(display-mode: standalone)')?.matches===true;
  const appleMobile=()=>/iP(?:hone|ad|od)/.test(env.navigator?.userAgent||'') ||
    (env.navigator?.platform==='MacIntel'&&env.navigator?.maxTouchPoints>1);
  const available=()=>env.isSecureContext && env.Notification && env.PushManager && serviceWorker();
  const current=(id,value)=>id===epoch ? (state=value) : state;

  async function localState() {
    // Desktop permission may exist even when there is no Push API.
    try {
      const registration=await serviceWorker()?.getRegistration('/');
      return {registration,sub:await registration?.pushManager?.getSubscription()||null};
    } catch { return {registration:null,sub:null}; }
  }

  function workerSupportsPush(worker) {
    if(!worker||typeof env.MessageChannel!=='function')return Promise.resolve(false);
    return new Promise(resolve=>{
      const channel=new env.MessageChannel();
      let timer;
      const finish=value=>{clearTimeout(timer);channel.port1.close();resolve(value);};
      channel.port1.onmessage=event=>finish(event.data?.argusPushVersion===1);
      timer=setTimeout(()=>finish(false),1500);
      try {worker.postMessage('argus-check-push-version',[channel.port2]);} catch {finish(false);}
    });
  }

  async function check({eligible=true}={}) {
    if (pending) return state;
    const id=++epoch;
    state='checking';manager=null;applicationServerKey=null;
    if (!eligible||typeof api!=='function') return current(id,'account');
    if (appleMobile()&&!standalone()) return current(id,'install');
    if (!available()) return current(id,'unsupported');
    const {registration,sub}=await localState();
    if(id!==epoch)return state;
    subscription=sub;
    if(permission()==='denied') return current(id,'denied');
    if(!registration?.pushManager||!await workerSupportsPush(registration.active)) return current(id,'worker');
    if(id!==epoch)return state;
    try {
      const config=await api('config');
      if(id!==epoch)return state;
      const key=config?.ready===true?decodeApplicationKey(config.public_key):null;
      if(!key)return current(id,'server');
      manager=registration.pushManager;applicationServerKey=key;
      if(sub) {
        const status=await api('status',{endpoint:sub.endpoint});
        if(id!==epoch)return state;
        if(status?.active===true)return current(id,'active');
      }
      return current(id,'ready');
    } catch(error) {
      return current(id,[404,501,503].includes(error?.status)?'server':'error');
    }
  }

  async function enable(language) {
    if (pending||state!=='ready'||!manager||!applicationServerKey) return state;
    pending=true;
    const id=epoch;
    let added=null;
    try {
      // PushManager.subscribe() must begin in the tap handler, not after an
      // awaited network call. Browser presents the permission prompt itself.
      added=subscription || await manager.subscribe({userVisibleOnly:true,applicationServerKey});
      if(id!==epoch){void added.unsubscribe().catch(()=>{});return state;}
      subscription=added;
      const serialized=added.toJSON();
      const response=await api('subscribe',{subscription:serialized,language:language==='en'?'en':'uk'});
      if(id!==epoch){void added.unsubscribe().catch(()=>{});return state;}
      if(response?.active!==true)throw new Error('subscription_not_confirmed');
      return current(id,'active');
    } catch {
      if(added) {
        // No confirmed delivery state: don't leave an orphaned browser sub.
        try {await added.unsubscribe();} catch {}
        if(id===epoch)subscription=null;
      }
      return current(id,permission()==='denied'?'denied':'error');
    } finally {
      if(id===epoch)pending=false;
    }
  }

  async function disable() {
    if(pending)return state;
    if(!subscription)return (state='ready');
    pending=true;
    const id=epoch, sub=subscription;
    try {
      const response=await api('unsubscribe',{endpoint:sub.endpoint});
      if(response?.active!==false)throw new Error('revocation_not_confirmed');
      try {await sub.unsubscribe();} catch {}
      if(id===epoch)subscription=null;
      return current(id,'ready');
    } catch {
      return current(id,'revoke_error');
    } finally {
      if(id===epoch)pending=false;
    }
  }

  // Closing the app must not call this. An explicit logout drops local push
  // access (no account or session token is kept in the service worker).
  async function revokeOnLogout() {
    const previous=subscription;
    const revocation=++epoch;pending=false;state='idle';subscription=null;manager=null;applicationServerKey=null;
    const {registration,sub}=await localState();
    try {await (previous||(revocation===epoch?sub:null))?.unsubscribe();} catch {}
    if(revocation!==epoch)return;
    try {for(const notice of await registration?.getNotifications?.()||[])if(notice.tag?.startsWith('argus-post-'))notice.close();} catch {}
  }

  return {check,enable,disable,revokeOnLogout,state:()=>state};
}

// Mobile browsers require a trusted tap; never open native permissions merely
// because the signed-in workspace loaded.
export function mobileDevice(env=globalThis) {
  const nav=env.navigator;
  return nav?.userAgentData?.mobile===true || /iP(?:hone|ad|od)|Android/i.test(nav?.userAgent||'') ||
    nav?.platform==='MacIntel'&&nav?.maxTouchPoints>1;
}

export function createMobilePushPrompt(devicePush,{env=globalThis,clock=Date.now}={}) {
  let generation=0,card=null;
  const snoozeMs=3*86400*1000;
  const close=()=>{generation++;card?.remove();card=null;};
  const key=stage=>'argus-mobile-push-snooze:'+stage;
  function snoozed(stage){
    try {const until=Number(env.localStorage?.getItem(key(stage)));return until>clock()&&until<=clock()+snoozeMs;}
    catch{return false;}
  }
  function postpone(stage){
    try{env.localStorage?.setItem(key(stage),String(clock()+snoozeMs));}catch{}
    close();
  }
  function node(tag,label){
    const element=env.document.createElement(tag);
    if(label)element.textContent=label;
    return element;
  }
  async function offer({eligible,language='uk'}={}) {
    if(!eligible||!mobileDevice(env)||!env.document?.body||card)return;
    const revision=++generation;
    const state=await devicePush.check({eligible});
    if(revision!==generation||!['ready','install'].includes(state)||snoozed(state))return;
    const en=language==='en', t=(uk,english)=>en?english:uk;
    const install=state==='install';
    const title=node('h2',install?t('Сповіщення на iPhone або iPad','Notifications on iPhone or iPad'):t('Сповіщення від ARGUS','Notifications from ARGUS'));
    title.id='argus-mobile-push-title';
    const panel=node('aside');panel.className='argus-mobile-push';
    panel.setAttribute('aria-labelledby',title.id);
    const description=node('p',install
      ? t('У браузері натисніть «Поділитися» → «На початковий екран». Відкрийте ARGUS з іконки, щоб дозволити сповіщення.','In your browser, tap Share → Add to Home Screen. Open ARGUS from its icon to enable notifications.')
      : t('Дозвольте повідомлення про нові пости, навіть коли ARGUS закритий.','Allow notifications for new posts even when ARGUS is closed.'));
    const status=node('p');status.className='argus-mobile-push__status';status.setAttribute('role','status');
    const actions=node('div');actions.className='argus-mobile-push__actions';
    const later=node('button',t('Не зараз','Not now'));later.type='button';later.className='btn btn--secondary';
    later.onclick=()=>postpone(state);
    if(!install){
      const enable=node('button',t('Дозволити сповіщення','Allow notifications'));
      enable.type='button';enable.className='btn btn--primary';
      // Invoke subscribe directly during the tap. A check/await first would
      // lose the transient user activation on WebKit.
      enable.onclick=()=>{
        enable.disabled=true;
        void devicePush.enable(language).then(next=>{
          if(revision!==generation)return;
          if(next==='active'){close();return;}
          status.textContent=next==='denied'
            ? t('Дозвіл вимкнено в налаштуваннях телефона.','Permission is disabled in your device settings.')
            : t('Не вдалося підключити цей пристрій. Перевірте у вкладці «Сповіщення».','Could not connect this device. Check the Notifications tab.');
          if(next!=='denied'){
            const link=node('a',t('Відкрити «Сповіщення»','Open Notifications'));
            link.href='#/notifications';link.onclick=close;status.append(' ',link);
          }
        });
      };
      actions.append(enable);
    }
    actions.append(later);panel.append(title,description,actions,status);
    env.document.body.append(panel);card=panel;
  }
  return {offer,close};
}
