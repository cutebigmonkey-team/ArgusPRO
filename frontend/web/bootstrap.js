/* Only the server session grants access to archive data. */
(() => {
  'use strict';
  const root = document.getElementById('app-root');
  const template = root.cloneNode(true);
  const connection = window.ArgusConnection;
  let pending, unlocked = false, booted = false;
  async function launch() {
    unlocked = true;
    document.title = 'ARGUS · Матеріали';
    history.replaceState(null, '', '#/archive');
    root.textContent = 'Завантаження матеріалів…';
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    else { await ArgusModule(); booted = true; }
  }
  function show(message = '') {
    unlocked = false;
    connection.forget();
    pending?.abort();
    window.ArgusArchive?.unmount();
    root.replaceChildren(...template.cloneNode(true).childNodes);
    document.title = 'Вхід · ARGUS';
    history.replaceState(null, '', '#/login');
    const form = root.querySelector('form');
    const input = root.querySelector('#access-key');
    const name = root.querySelector('#login-name');
    const submit = root.querySelector('[type=submit]');
    const error = root.querySelector('[role=alert]');
    error.textContent = message;
    input.disabled = name.disabled = !connection.ready;
    submit.disabled = false;
    root.querySelector('.login-toggle').disabled = !connection.ready;
    root.querySelector('.login-toggle').addEventListener('click', event => {
      const visible = input.type === 'password';
      input.type = visible ? 'text' : 'password';
      event.currentTarget.textContent = visible ? 'Приховати' : 'Показати';
      event.currentTarget.setAttribute('aria-pressed', String(visible));
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (submit.disabled) return;
      if (!connection.ready) {
        error.textContent = 'Ця збірка працює на ПК. Запустіть Open-Argus.cmd у папці argusDB.';
        return;
      }
      submit.disabled = true; error.textContent = '';
      const key = input.value; input.value = '';
      const username = name.value.trim().toLowerCase();
      pending = new AbortController();
      const timeout = setTimeout(() => pending.abort(), 12000);
      try {
        await connection.request('/login', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({username, key}), signal: pending.signal,
        });
        await connection.request('/session', {signal: pending.signal});
        await launch();
      } catch (e) {
        error.textContent = e.name === 'AbortError' || e instanceof TypeError
          ? 'Сервер не відповідає. Спробуйте пізніше або зверніться до власника Argus.' : e.message;
        submit.disabled = false;
      } finally { clearTimeout(timeout); }
    });
  }
  window.ArgusLogin = {show};
  async function start() {
    if (!connection.local) { show(); return; }
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const session = await connection.request('/session', {signal: controller.signal});
      if (session.authenticated !== true) { show(); return; }
      await launch();
    } catch (error) { show(error.status === 401 ? '' : 'Сервер не відповідає. Перевірте, чи запущено Argus.'); }
    finally { clearTimeout(timeout); }
  }
  // The WASM router remains registered after logout. Restore the login screen
  // after its history handlers, including direct hash navigation and Back.
  for (const event of ['popstate', 'hashchange']) window.addEventListener(event, () => {
    if (!unlocked) queueMicrotask(() => { if (!unlocked) show(); });
  });
  start();
})();
