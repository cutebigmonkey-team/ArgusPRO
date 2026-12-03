const OFFLOAD_CHARS = 256 * 1024;
const workerSource = 'self.onmessage=function(e){try{self.postMessage({ok:true,value:JSON.parse(e.data)})}catch(err){self.postMessage({ok:false,message:String(err&&err.message||err)})}}';

function inBrowser() {
  return typeof document !== 'undefined' && typeof Worker === 'function' && typeof Blob === 'function';
}

export function parseJson(text) {
  if (typeof text !== 'string') throw new TypeError('JSON text required');
  if (text.length < OFFLOAD_CHARS || !inBrowser()) return JSON.parse(text);
  const url = URL.createObjectURL(new Blob([workerSource], {type: 'text/javascript'}));
  return new Promise((resolve, reject) => {
    let worker;
    const finish = (fn, value) => {
      try { worker.terminate(); } catch { /* already stopped */ }
      URL.revokeObjectURL(url);
      fn(value);
    };
    try {
      worker = new Worker(url);
    } catch {
      URL.revokeObjectURL(url);
      try { resolve(JSON.parse(text)); } catch (error) { reject(error); }
      return;
    }
    worker.onmessage = event => {
      if (event.data && event.data.ok) finish(resolve, event.data.value);
      else finish(reject, new Error(event.data && event.data.message || 'Не вдалося розібрати JSON'));
    };
    worker.onerror = () => {
      try { worker.terminate(); } catch { /* already stopped */ }
      URL.revokeObjectURL(url);
      try { resolve(JSON.parse(text)); } catch (error) { reject(error); }
    };
    worker.postMessage(text);
  });
}
