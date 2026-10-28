/* Only the server session grants access to archive data. */
(() => {
  'use strict';
  const root = document.getElementById('app-root');
  const template = root.cloneNode(true);
  const local = location.hostname === '127.0.0.1';
  let pending, unlocked = false;
  function show(message = '') {
    unlocked = false;
    pending?.abort();
    window.ArgusArchive?.unmount();
    root.replaceChildren(...template.cloneNode(true).childNodes);
    document.title = 'Вхід · ARGUS';
    history.replaceState(null, '', '#/login');
    const form = root.querySelector('form');
    const input = root.querySelector('#access-key');
    const submit = root.querySelector('[type=submit]');
    const error = root.querySelector('[role=alert]');
    error.textContent = message;
    if (!local) {
      // Public Pages cannot authenticate against the loopback-only API.
      // Navigate first; the access key is entered exclusively on the local origin.
      root.querySelector('label[for="access-key"]').remove();
      root.querySelector('.login-input-wrap').remove();
      submit.disabled = false;
      form.addEventListener('submit', event => {
        event.preventDefault();
        location.assign('http://127.0.0.1:8765/#/login');
      });
      return;
    }
    input.disabled = submit.disabled = false;
    root.querySelector('.login-toggle').disabled = false;
    root.querySelector('.login-toggle').addEventListener('click', event => {
      const visible = input.type === 'password';
      input.type = visible ? 'text' : 'password';
      event.currentTarget.textContent = visible ? 'Приховати' : 'Показати';
      event.currentTarget.setAttribute('aria-pressed', String(visible));
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (!local || submit.disabled) return;
      submit.disabled = true; error.textContent = '';
      const key = input.value.trim(); input.value = '';
      pending = new AbortController();
      const timeout = setTimeout(() => pending.abort(), 12000);
      try {
        const response = await fetch('/api/archive/login', {
          method: 'POST', credentials: 'same-origin', cache: 'no-store',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({key}), signal: pending.signal,
        });
        if (!response.ok) throw new Error(response.status === 401
          ? 'Невірний ключ доступу. Спробуйте ще раз.'
          : response.status === 429 ? 'Забагато спроб. Зачекайте хвилину.'
          : 'Не вдалося увійти. Перевірте, чи працює локальний архів.');
        history.replaceState(null, '', '#/archive');
        location.reload();
      } catch (e) {
        error.textContent = e.name === 'AbortError' || e instanceof TypeError
          ? 'Архів не відповідає. Запустіть Open-Argus.cmd у папці D:\\argusDB і повторіть спробу.' : e.message;
        submit.disabled = false;
      } finally { clearTimeout(timeout); }
    });
  }
  window.ArgusLogin = {show};
  async function start() {
    if (!local) { show(); return; }
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch('/api/archive/session', {
        credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      });
      if (!response.ok) { show(response.status === 401 ? '' : 'Архів тимчасово недоступний.'); return; }
      const session = await response.json();
      if (session.authenticated !== true) { show(); return; }
      unlocked = true;
      document.title = 'ARGUS · Матеріали';
      history.replaceState(null, '', '#/archive');
      root.textContent = 'Завантаження матеріалів…';
      await ArgusModule();
    } catch { show('Архів не відповідає. Перевірте, чи запущено Open-Argus.cmd.'); }
    finally { clearTimeout(timeout); }
  }
  // The WASM router remains registered after logout. Restore the login screen
  // after its history handlers, including direct hash navigation and Back.
  for (const event of ['popstate', 'hashchange']) window.addEventListener(event, () => {
    if (!unlocked) queueMicrotask(() => { if (!unlocked) show(); });
  });
  start();
})();
