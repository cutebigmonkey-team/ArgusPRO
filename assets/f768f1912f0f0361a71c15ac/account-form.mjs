export function mountAccountForm(document, send) {
  const byId = id => document.getElementById(id);
  const panel = byId('account-panel'), methods = byId('login-methods'), form = byId('account-form');
  const email = byId('account-email'), confirm = byId('account-confirm'), register = byId('account-registration');
  const submit = byId('account-submit'), step = byId('account-step'), status = byId('account-status');
  let purpose, revision = 0, opener;

  function setStage(verifying, focus = true) {
    ++revision;
    submit.disabled = false;
    email.readOnly = false;
    confirm.hidden = confirm.disabled = !verifying;
    register.hidden = register.disabled = !verifying || purpose !== 'register';
    submit.textContent = verifying ? (purpose === 'register' ? 'Створити обліковий запис' : 'Зберегти новий пароль') : 'Надіслати код на пошту';
    step.textContent = verifying ? 'Запросити новий код' : 'Вже маю код';
    if (focus) (verifying && email.value ? byId('account-code') : email).focus();
  }
  function close() {
    ++revision;
    panel.hidden = true;
    form.reset();
    email.readOnly = false;
    status.textContent = '';
  }
  for (const button of document.querySelectorAll('[data-account-action]')) {
    button.addEventListener('click', () => {
      close();
      purpose = button.dataset.accountAction;
      opener = button;
      methods.hidden = true;
      panel.hidden = false;
      byId('account-title').textContent = purpose === 'register' ? 'Реєстрація працівника ДСНС' : 'Відновлення пароля';
      setStage(false);
    });
  }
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
      status.textContent = 'Вкажіть службову адресу @dsns.gov.ua.';
      email.focus();
      return;
    }
    const current = revision, requesting = confirm.hidden;
    const body = {email: address};
    if (!requesting) {
      body.code = byId('account-code').value;
      body.password = byId('account-password').value;
      if (purpose === 'register') {
        body.username = byId('account-username').value;
        body.organization = byId('account-organization').value;
      }
    }
    submit.disabled = true;
    email.readOnly = true;
    status.textContent = requesting ? 'Надсилаємо запит…' : 'Перевіряємо код…';
    try {
      const result = await send(purpose, requesting ? 'request' : 'confirm', body);
      if (current !== revision) return;
      if (requesting) {
        status.textContent = purpose === 'register' ? 'Для нової службової адреси код надійде на пошту. Він діє 15 хвилин.' :
          'Якщо адресу прив’язано до облікового запису, код надійде на пошту. Він діє 15 хвилин.';
        setStage(true);
      } else {
        close();
        methods.hidden = false;
        byId('login-username').value = result.username;
        byId('password-availability').textContent = purpose === 'register' ?
          'Обліковий запис створено. Увійдіть зі своїм паролем.' : 'Пароль змінено. Увійдіть із новим паролем.';
        byId('login-password-input').value = '';
        byId('login-password-input').focus();
      }
    } catch (error) {
      if (current === revision) status.textContent = error.message;
    } finally {
      if (current === revision) {
        submit.disabled = false;
        email.readOnly = false;
      }
    }
  });
  return {close};
}
