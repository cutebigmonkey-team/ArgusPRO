/* Remember the same theme key the app already reads: localStorage argus-theme. */
(function () {
  var KEY = 'argus-theme';
  function current() {
    return document.documentElement.classList.contains('dark') ? 'dark' : 'light';
  }
  function saved() {
    try {
      var value = localStorage.getItem(KEY);
      if (value === 'dark' || value === 'light') return value;
    } catch (error) {}
    return 'light';
  }
  function paint(theme) {
    var dark = theme === 'dark';
    document.documentElement.classList.toggle('dark', dark);
    document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
    var label = dark ? 'Темна тема' : 'Світла тема';
    document.querySelectorAll('.login-theme').forEach(function (button) {
      var text = button.querySelector('[data-theme-label]');
      if (text) text.textContent = label;
      button.setAttribute('aria-pressed', String(dark));
    });
  }
  function apply(theme) {
    var next = theme === 'dark' ? 'dark' : 'light';
    try { localStorage.setItem(KEY, next); } catch (error) {}
    paint(next);
  }
  paint(saved());
  function paintLabels() { paint(saved()); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', paintLabels);
  else paintLabels();
  document.addEventListener('click', function (event) {
    var button = event.target.closest && event.target.closest('.login-theme');
    if (!button) return;
    apply(current() === 'dark' ? 'light' : 'dark');
  });
  window.ArgusLoginTheme = { current: current, apply: apply, paint: paint };
})();
