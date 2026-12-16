export function mountAccountForm(document, send) {
  const byId = id => document.getElementById(id);
  const panel = byId('account-panel'), methods = byId('login-methods'), form = byId('account-form');
  const email = byId('account-email'), confirm = byId('account-confirm'), register = byId('account-registration');
  const submit = byId('account-submit'), step = byId('account-step'), status = byId('account-status');
  let purpose, revision = 0, opener;

  function conceal(id) {
    const input = byId(id);
    const button = document.querySelector('[data-toggle="' + id + '"]');
    input.type = 'password';
    button.textContent = 'Показати';
    button.setAttribute('aria-pressed', 'false');
  }
  function clearVerification() {
    byId('account-code').value = '';
    byId('account-password').value = '';
    conceal('account-password');
  }
  function setStage(verifying, focus = true) {
    ++revision;
    form.removeAttribute('aria-busy');
    submit.disabled = false;
    email.readOnly = false;
    if (!verifying) clearVerification();
    byId('account-stage').textContent = verifying ? 'Крок 2 із 2 · Підтвердження' : 'Крок 1 із 2 · Електронна пошта';
    const instructions = byId('account-instructions');
    instructions.textContent = verifying
      ? 'Перевірте адресу, введіть код із листа та створіть новий пароль.'
      : purpose === 'reset' ? 'Використайте службову адресу в домені @dsns.gov.ua.' : '';
    instructions.hidden = !instructions.textContent;
    confirm.hidden = confirm.disabled = !verifying;
    register.hidden = register.disabled = !verifying || purpose !== 'register';
    submit.textContent = verifying ? (purpose === 'register' ? 'Створити обліковий запис' : 'Зберегти новий пароль') : 'Надіслати код на пошту';
    step.textContent = verifying ? 'Запросити новий код' : 'Уже маю код';
    if (focus) (verifying && email.value ? byId('account-code') : email).focus();
  }
  function close() {
    ++revision;
    panel.hidden = true;
    form.reset();
    clearVerification();
    email.removeAttribute('aria-invalid');
    form.removeAttribute('aria-busy');
    conceal('login-password-input');
    conceal('change-new');
    email.readOnly = false;
    status.textContent = '';
  }
  for (const button of document.querySelectorAll('[data-account-action]')) {
    button.addEventListener('click', () => {
      close();
      byId('login-password-input').value = '';
      purpose = button.dataset.accountAction;
      opener = button;
      methods.hidden = true;
      panel.hidden = false;
      byId('account-title').textContent = purpose === 'register' ? 'Реєстрація' : 'Відновлення пароля';
      setStage(false);
    });
  }
  email.addEventListener('input', () => {
    email.removeAttribute('aria-invalid');
    status.textContent = '';
  });
  panel.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      byId('account-back').click();
    }
  });
  byId('account-back').addEventListener('click', () => {
    close();
    methods.hidden = false;
    opener?.focus();
  });
  step.addEventListener('click', () => {
    status.textContent = '';
    setStage(confirm.hidden);
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const address = email.value.trim().toLowerCase();
    if (!address.endsWith('@dsns.gov.ua')) {
      status.textContent = 'Вкажіть адресу з доменом @dsns.gov.ua.';
      email.setAttribute('aria-invalid', 'true');
      email.focus();
      return;
    }
    const current = revision, requesting = confirm.hidden;
    const body = {email: address};
    if (!requesting) {
      body.code = byId('account-code').value;
      body.password = byId('account-password').value;
      if (purpose === 'register') {
        body.organization = byId('account-organization').value;
      }
    }
    form.setAttribute('aria-busy', 'true');
    submit.disabled = true;
    email.readOnly = true;
    status.textContent = requesting ? 'Надсилаємо запит…' : 'Перевіряємо код…';
    try {
      await send(purpose, requesting ? 'request' : 'confirm', body);
      if (current !== revision) return;
      if (requesting) {
        status.textContent = purpose === 'register' ? 'Якщо ця адреса ще не зареєстрована, на неї надійде код. Він діє 15 хвилин.' :
          'Якщо адресу прив’язано до облікового запису, код надійде на пошту. Він діє 15 хвилин.';
        setStage(true);
      } else {
        close();
        methods.hidden = false;
        byId('login-username').value = address;
        byId('password-availability').textContent = purpose === 'register' ?
          'Обліковий запис створено. Увійдіть за електронною адресою та паролем.' : 'Пароль змінено. Увійдіть із новим паролем.';
        byId('login-password-input').value = '';
        byId('login-password-input').focus();
      }
    } catch {
      if (current !== revision) return;
      status.textContent = !document.defaultView.navigator.onLine
        ? 'Немає з’єднання. Перевірте мережу та повторіть спробу.'
        : requesting
          ? 'Не вдалося надіслати запит. Перевірте адресу та повторіть спробу пізніше.'
          : 'Не вдалося підтвердити запит. Перевірте код і пароль або запросіть новий код.';
    } finally {
      if (current === revision) {
        form.removeAttribute('aria-busy');
        submit.disabled = false;
        email.readOnly = false;
      }
    }
  });
  return {close};
}
