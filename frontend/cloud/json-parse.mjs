const WORKER_MIN = 512 * 1024;

export async function parseJsonBytes(bytes) {
  const size = bytes?.byteLength ?? bytes?.length ?? 0;
  if (size >= WORKER_MIN && typeof Worker === 'function' && typeof document !== 'undefined') {
    try { return await parseInWorker(bytes); }
    catch { /* The main thread still has the bytes. */ }
  }
  return JSON.parse(new TextDecoder().decode(bytes));
}

function parseInWorker(bytes) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./json-worker.js', import.meta.url));
    const timer = setTimeout(() => {
      worker.terminate();
      reject(new Error('Розбір JSON перевищив час очікування.'));
    }, 20000);
    const finish = () => { clearTimeout(timer); worker.terminate(); };
    worker.onmessage = event => {
      finish();
      if (event.data?.ok) resolve(event.data.value);
      else reject(new Error(event.data?.error || 'Не вдалося розібрати JSON.'));
    };
    worker.onerror = () => { finish(); reject(new Error('Фоновий розбір JSON недоступний.')); };
    const copy = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    worker.postMessage(copy, [copy]);
  });
}
