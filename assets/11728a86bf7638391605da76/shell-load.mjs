const styles = new Map();
let appPromise = null;

export function ensureStyles(file) {
  const href = new URL(file, import.meta.url).href;
  const pending = styles.get(href);
  if (pending) return pending;
  const next = new Promise(resolve => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    link.onload = () => resolve();
    link.onerror = () => resolve();
    document.head.append(link);
  });
  styles.set(href, next);
  return next;
}

export function ensureApp() {
  if (typeof window.ArgusModule === 'function') return Promise.resolve();
  if (appPromise) return appPromise;
  appPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = new URL('./app.js', import.meta.url).href;
    script.onload = () => resolve();
    script.onerror = () => {
      appPromise = null;
      reject(new Error('Не вдалося завантажити інтерфейс ARGUS.'));
    };
    document.head.append(script);
  });
  return appPromise;
}
