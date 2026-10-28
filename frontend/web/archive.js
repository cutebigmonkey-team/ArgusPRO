/* Protected archive view. Imported content is always rendered as text, never HTML. */
(() => {
  'use strict';
  let cleanup = () => {};
  const endpoint = '/api/archive';
  const labels = {'yt-dlp': 'Відео та субтитри', archivebox: 'Збережена сторінка', sherlock: 'Кандидати у джерела'};
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const button = (text, callback, cls = '') => {
    const node = el('button', 'archive-button ' + cls, text);
    node.type = 'button';
    node.addEventListener('click', callback);
    return node;
  };
  const date = value => value ? new Date(value).toLocaleString('uk-UA') : '—';
  const bytes = n => n >= 1048576 ? (n / 1048576).toFixed(1) + ' МіБ' : n >= 1024 ? (n / 1024).toFixed(1) + ' КіБ' : n + ' Б';
  const basename = name => String(name).replaceAll('\\', '/').split('/').pop();
  function fileUrl(file, download = false) {
    if (!/^[a-f0-9]{64}$/.test(file.sha256)) throw new Error('Invalid attachment');
    if (window.ArgusConnection) return window.ArgusConnection.mediaUrl(file, download);
    const params = new URLSearchParams({name: basename(file.name)});
    if (download) params.set('download', '1');
    return endpoint + '/media/' + file.sha256 + '?' + params;
  }
  async function request(path, options = {}) {
    if (window.ArgusConnection) return window.ArgusConnection.request(path, options);
    const response = await fetch(endpoint + path, {credentials: 'same-origin', cache: 'no-store', ...options});
    if (!response.ok) {
      const error = new Error(response.status === 401 ? 'Невірний ключ або сеанс завершено.' : response.status === 429 ? 'Забагато спроб. Зачекайте хвилину.' : 'Не вдалося отримати дані. Перевірте, чи працює локальний API.');
      error.status = response.status;
      throw error;
    }
    return response.json();
  }
  function material(item) {
    const card = el('article', 'archive-card');
    const head = el('div', 'archive-card__head');
    const name = labels[item.tool] || 'Імпортований матеріал';
    head.append(el('h2', '', name), el('span', 'archive-badge', item.tool || item.platform));
    if (item.sample) head.append(el('span', 'archive-badge archive-badge--demo', 'Тестові дані'));
    card.append(head);
    card.append(el('p', 'archive-meta', 'Імпортовано: ' + date(item.imported_at)));
    if (item.published_at) card.append(el('p', 'archive-meta', 'Опубліковано: ' + date(item.published_at)));
    const text = String(item.text || 'Текст відсутній.');
    const content = el('p', 'archive-text', text.slice(0, 2500));
    card.append(content);
    if (text.length > 2500) card.append(button('Показати весь текст', event => {
      content.textContent = text;
      event.currentTarget.remove();
    }));
    if (item.tool === 'sherlock') card.append(el('p', 'archive-note', 'Збіги username — кандидати для ручного перегляду. Особу не підтверджено; джерела не активовані.'));
    try {
      const source = new URL(item.url);
      if (['http:', 'https:'].includes(source.protocol)) {
        const link = el('a', 'archive-source', 'Відкрити оригінал ↗');
        link.href = source.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        card.append(link);
      }
    } catch { /* Invalid imported URL is not turned into a link. */ }
    const files = Array.isArray(item.files) ? item.files : [];
    const movie = files.find(f => /\.mp4$/i.test(f.name));
    const picture = files.find(f => /\.(png|jpe?g|gif|webp)$/i.test(f.name));
    if (movie) {
      const video = el('video', 'archive-video');
      video.controls = true;
      video.crossOrigin = 'anonymous';
      video.preload = 'none';
      video.src = fileUrl(movie);
      const caption = files.find(f => /\.vtt$/i.test(f.name));
      if (caption) {
        const track = el('track');
        track.kind = 'subtitles'; track.label = 'Субтитри'; track.srclang = 'en';
        track.src = fileUrl(caption);
        video.append(track);
      }
      card.append(video);
    } else if (picture) {
      const img = el('img', 'archive-image');
      img.src = fileUrl(picture); img.loading = 'lazy'; img.alt = 'Вкладення матеріалу';
      card.append(img);
    }
    if (files.length) {
      const details = el('details', 'archive-files');
      details.append(el('summary', '', `Вкладення · ${files.length}`));
      const list = el('ul');
      for (const file of files) {
        const row = el('li');
        const link = el('a', '', basename(file.name));
        link.href = fileUrl(file, true);
        link.download = basename(file.name);
        row.append(link, el('span', '', bytes(file.size)));
        list.append(row);
      }
      details.append(list); card.append(details);
    }
    return card;
  }
  function mount(root) {
    cleanup();
    let disposed = false, timer, debounce, controller, offset = 0, query = '', sample = 'all', generation = 0;
    let cards = new Map(), signature = '';
    const container = el('section', 'archive-view');
    const shell = root.closest('.dashboard-shell');
    shell?.classList.add('archive-shell');
    root.replaceChildren(container);
    const heading = el('header', 'archive-heading');
    const title = el('div');
    title.append(el('p', 'archive-eyebrow', 'ARGUS / ЛОКАЛЬНИЙ АРХІВ'), el('h1', '', 'Отримані матеріали'));
    heading.append(title);
    const content = el('div');
    container.append(heading, content);
    const status = el('p', 'archive-status');
    status.setAttribute('role', 'status');
    cleanup = () => {
      disposed = true; generation++;
      shell?.classList.remove('archive-shell');
      clearInterval(timer); clearTimeout(debounce); controller?.abort();
      for (const video of container.querySelectorAll('video')) {
        video.pause(); video.removeAttribute('src'); video.load();
      }
    };
    function login(message = '') {
      if (window.ArgusLogin) { window.ArgusLogin.show(message); return; }
      clearInterval(timer); controller?.abort(); generation++;
      cards.clear(); signature = '';
      heading.querySelector('.archive-logout')?.remove();
      content.replaceChildren();
      const panel = el('form', 'archive-login');
      panel.append(el('h2', '', 'Доступ до вашого архіву'), el('p', '', 'Введіть ключ доступу з папки argusDB. Він не зберігається в браузері.'));
      const label = el('label', '', 'Ключ доступу');
      const input = el('input');
      input.type = 'password'; input.autocomplete = 'off'; input.required = true;
      input.maxLength = 128; label.append(input);
      const submit = el('button', 'archive-button archive-button--primary', 'Відкрити архів');
      submit.type = 'submit';
      const error = el('p', 'archive-error', message); error.setAttribute('role', 'alert');
      panel.append(label, submit, error);
      panel.addEventListener('submit', async event => {
        event.preventDefault(); submit.disabled = true; error.textContent = '';
        const key = input.value.trim(); input.value = '';
        try {
          await request('/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({key})});
          const session = await request('/session');
          if (!disposed) show(session);
        } catch (e) { if (!disposed) error.textContent = e.message; }
        finally { submit.disabled = false; }
      });
      content.append(panel);
    }
    function show(session) {
      if (disposed) return;
      content.replaceChildren();
      heading.querySelector('.archive-logout')?.remove();
      heading.append(button('Вийти', async () => {
        try { await request('/logout', {method: 'POST'}); if (!disposed) login(); }
        catch (e) { status.textContent = e.message; }
      }, 'archive-logout'));
      content.append(el('p', 'archive-subtitle', session.archive_label + ' · Оновлення кожні 10 секунд після імпорту'));
      const stats = el('div', 'archive-stats');
      const controls = el('div', 'archive-controls');
      const searchLabel = el('label', '', 'Пошук у матеріалах');
      const search = el('input'); search.type = 'search'; search.placeholder = 'Текст, інструмент або ідентифікатор';
      search.value = query; searchLabel.append(search);
      const modeLabel = el('label', '', 'Показувати');
      const mode = el('select');
      mode.setAttribute('aria-label', 'Показувати');
      for (const [value, name] of [['all', 'Усі матеріали'], ['production', 'Робочі матеріали'], ['demo', 'Тестові матеріали']]) {
        const option = el('option', '', name); option.value = value; mode.append(option);
      }
      mode.value = sample; modeLabel.append(mode);
      const refresh = button('Оновити', () => load());
      controls.append(searchLabel, modeLabel, refresh);
      const grid = el('div', 'archive-grid');
      const pager = el('nav', 'archive-pager'); pager.setAttribute('aria-label', 'Сторінки матеріалів');
      const previous = button('← Назад', () => {offset = Math.max(0, offset - 24); load();});
      const pageLabel = el('span');
      const next = button('Далі →', () => {offset += 24; load();});
      pager.append(previous, pageLabel, next);
      content.append(stats, controls, status, grid, pager);
      search.addEventListener('input', () => {
        clearTimeout(debounce);
        debounce = setTimeout(() => {query = search.value; offset = 0; load();}, 300);
      });
      mode.addEventListener('change', () => {sample = mode.value; offset = 0; load();});
      async function load() {
        if (disposed || document.hidden) return;
        controller?.abort(); controller = new AbortController(); const requestId = ++generation;
        refresh.disabled = true;
        try {
          const params = new URLSearchParams({q: query, sample, offset: String(offset)});
          const data = await request('/materials?' + params, {signal: controller.signal});
          if (disposed || requestId !== generation) return;
          if (offset && !data.items.length) {offset = 0; return load();}
          const newSignature = JSON.stringify([data.total, data.packages, data.last_import]);
          if (newSignature !== signature) {
            signature = newSignature;
            stats.replaceChildren();
            for (const [name, value] of [['Матеріалів', data.total], ['Імпортованих пакетів', data.packages], ['Останній імпорт', date(data.last_import)]]) {
              const block = el('div'); block.append(el('span', '', name), el('strong', '', String(value))); stats.append(block);
            }
          }
          const current = new Set(data.items.map(item => item.id));
          for (const [id, entry] of cards) if (!current.has(id)) {entry.node.remove(); cards.delete(id);}
          grid.querySelector('.archive-empty')?.remove();
          data.items.forEach((item, index) => {
            const value = JSON.stringify(item); let entry = cards.get(item.id);
            if (!entry || entry.signature !== value) {
              const node = material(item); entry?.node.replaceWith(node);
              entry = {node, signature: value}; cards.set(item.id, entry);
            }
            if (grid.children[index] !== entry.node) grid.insertBefore(entry.node, grid.children[index] || null);
          });
          if (!data.items.length) grid.append(el('div', 'archive-empty', data.packages ? 'За цими фільтрами матеріалів немає.' : 'Архів поки порожній. Після успішного імпорту матеріали з’являться тут автоматично.'));
          previous.disabled = offset === 0; next.disabled = offset + data.limit >= data.total;
          pageLabel.textContent = data.total ? `${offset + 1}–${Math.min(offset + data.limit, data.total)} із ${data.total}` : '0 матеріалів';
          status.className = 'archive-status';
          status.textContent = 'Підключено · Перевірено ' + new Date().toLocaleTimeString('uk-UA');
        } catch (e) {
          if (e.name === 'AbortError' || disposed || requestId !== generation) return;
          if (e.status === 401) {login('Сеанс завершено. Увійдіть знову.'); return;}
          status.className = 'archive-status archive-error'; status.textContent = e.message;
        } finally { if (requestId === generation) refresh.disabled = false; }
      }
      load(); clearInterval(timer); timer = setInterval(load, 10000);
    }
    request('/session').then(session => {if (!disposed) show(session);})
      .catch(error => {if (!disposed) login(error.status === 401 ? '' : error.message);});
  }
  window.ArgusArchive = {mount, unmount: () => cleanup()};
})();
