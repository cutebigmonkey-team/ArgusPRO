/* Local-only build. Session credentials are held by an HttpOnly cookie. */
(() => {
  'use strict';
  const local = location.hostname === '127.0.0.1';
  const endpoint = location.origin + '/api/archive';
  async function request(path, options = {}) {
    if (!local) throw new Error('Запустіть Open-Argus.cmd у папці argusDB на ПК.');
    const response = await fetch(endpoint + path, {...options,
      credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'no-referrer'});
    if (!response.ok) {
      const error = new Error(response.status === 401 ? 'Невірний логін або ключ, чи сеанс завершено.'
        : response.status === 429 ? 'Забагато спроб. Зачекайте хвилину.' : 'Сервер тимчасово недоступний.');
      error.status = response.status;
      throw error;
    }
    return response.json();
  }
  function mediaUrl(file, download) {
    if (!local || !/^[a-f0-9]{64}$/.test(file.sha256)) throw new Error('Invalid attachment');
    const url = new URL(endpoint + '/media/' + file.sha256);
    url.searchParams.set('name', String(file.name).replaceAll('\\', '/').split('/').pop());
    if (download) url.searchParams.set('download', '1');
    return url.href;
  }
  window.ArgusConnection = {local, ready: local, request, mediaUrl, forget: () => {}};
})();
