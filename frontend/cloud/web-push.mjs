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
