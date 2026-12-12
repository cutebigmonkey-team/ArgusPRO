import {randomBytes} from 'node:crypto';
import {hashPassword, normalizeUsername, sha256Hex, validatePassword} from './crypto.mjs';

const ttl = 15 * 60;
const emailPattern = /^[a-z0-9]+(?:[._+-][a-z0-9]+)*@dsns\.gov\.ua$/;
const invalidCode = 'Код недійсний або вже використаний. Запросіть новий код.';
const mailUnavailable = 'Поштовий сервіс тимчасово недоступний. Спробуйте пізніше.';
const accepted = {status: 202, data: {ok: true}};

function fail(status, message) {
  return {status, data: {error: message}};
}

function mailbox(value) {
  if (typeof value !== 'string') return '';
  const email = value.trim().toLowerCase();
  return email.split('@')[0].length <= 64 && emailPattern.test(email) ? email : '';
}

// Login and recovery must resolve a mailbox to the same stable account.
// The reserved address only applies before the owner's first verified binding.
export function createMailboxDirectory({db, ownerEmail, ownerDigest}) {
  const configuredOwner = mailbox(ownerEmail);
  const ownerHash = configuredOwner ? sha256Hex(configuredOwner) : ownerDigest;
  const isOwner = email => sha256Hex(email) === ownerHash;
  async function find(address) {
    const email = mailbox(address);
    if (!email) return null;
    return db.prepare(`select * from auth_users
      where verified_email=? or (username='franchuk' and verified_email is null and ?=1)
      order by verified_email is null limit 1`).bind(email, Number(isOwner(email))).first();
  }
  return {find, isOwner};
}

export function createAccountEmail({db, apiKey, from, ownerEmail, ownerDigest, transport = fetch,
  now = () => Math.floor(Date.now() / 1000)}) {
  const directory = createMailboxDirectory({db, ownerEmail, ownerDigest});
  const {isOwner} = directory;
  const stmt = (query, ...values) => db.prepare(query).bind(...values);

  async function rateAllowed(ip, action, at) {
    const period = Math.floor(at / 900);
    const bucket = sha256Hex([period, action, ip].join(':'));
    await db.batch([
      stmt('delete from auth_email_limits where expires <= ?', at),
      stmt('delete from auth_email_codes where expires <= ?', at),
    ]);
    const row = await stmt(`insert into auth_email_limits(bucket,expires,attempts) values (?,?,1)
      on conflict(bucket) do update set attempts=auth_email_limits.attempts+1
      where auth_email_limits.attempts < ? returning attempts`,
      bucket, (period + 1) * 900, action === 'request' ? 10 : 20).first();
    return Boolean(row);
  }

  async function requestCode(purpose, email, at) {
    if (!apiKey || !from) return fail(503, mailUnavailable);
    const user = await directory.find(email);
    if (purpose === 'reset' ? !user?.enabled : (user || isOwner(email))) return accepted;

    const code = randomBytes(10).toString('hex').toUpperCase();
    const digest = sha256Hex(code);
    const reservation = await stmt(`insert into auth_email_codes(purpose,email,digest,issued_at,expires,username,version)
      values (?,?,?,?,?,?,?) on conflict(purpose,email) do update set
      digest=excluded.digest, issued_at=excluded.issued_at, expires=excluded.expires,
      username=excluded.username, version=excluded.version
      where auth_email_codes.issued_at <= ? returning digest`,
      purpose, email, digest, at, at + ttl, user?.username ?? null, user?.version ?? null, at - 60).first();
    if (!reservation) return accepted;

    const subject = purpose === 'register' ? 'Підтвердження реєстрації в ARGUS' : 'Відновлення пароля ARGUS';
    try {
      const response = await transport('https://api.resend.com/emails', {
        method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
        headers: {Authorization: 'Bearer ' + apiKey, 'Content-Type': 'application/json', 'Idempotency-Key': digest},
        body: JSON.stringify({from, to: [email], subject,
          text: subject + '\n\nВаш код: ' + code.match(/.{4}/g).join('-') +
            '\nВведіть його на сторінці входу ARGUS протягом 15 хвилин. Якщо ви не робили запиту, проігноруйте цей лист.'}),
      });
      if (!response.ok || !(await response.json()).id) throw Error('mail_failed');
    } catch {
      await stmt('delete from auth_email_codes where digest=?', digest).run();
      return fail(503, mailUnavailable);
    }
    return accepted;
  }

  async function confirm(purpose, email, body, at) {
    const code = typeof body.code === 'string' ? body.code.replace(/[-\s]/g, '').toUpperCase() : '';
    if (!/^[0-9A-F]{20}$/.test(code)) return fail(400, invalidCode);
    const digest = sha256Hex(code);
    const live = 'from auth_email_codes where digest=? and purpose=? and email=? and expires>?';
    const proof = [digest, purpose, email, at];
    const challenge = await stmt('select username,version ' + live, ...proof).first();
    if (!challenge) return fail(400, invalidCode);
    try { validatePassword(body.password); } catch { return fail(400, 'Пароль має містити від 16 до 128 символів.'); }

    let name, organization;
    if (purpose === 'register') {
      // Cached clients can still send a legacy username. New clients only need the mailbox.
      if (body.username === undefined || mailbox(body.username) === email) {
        name = 'reader-' + randomBytes(16).toString('hex');
      } else {
        try { name = normalizeUsername(body.username); } catch { return fail(400, 'Оновіть сторінку й повторіть реєстрацію.'); }
      }
      organization = typeof body.organization === 'string' ? body.organization.trim() : '';
      if (!organization || organization.length > 160) return fail(400, 'Вкажіть вашу організацію ДСНС.');
      if (isOwner(email)) return fail(409, 'Для цієї адреси скористайтеся відновленням пароля.');
    }
    const {salt, hash} = await hashPassword(body.password);
    const credentials = [salt.toString('base64'), hash.toString('base64')];
    // Recheck proof and account version in the actual write, inside one D1 transaction.
    const update = purpose === 'register'
      ? stmt(`insert or ignore into auth_users(username,display,verified_email,organization,salt,hash,created_at)
          select ?,?,?,?,?,?,? ` + live, name, email, email, organization, ...credentials, at, ...proof)
      : stmt(`update auth_users set salt=?, hash=?, verified_email=?, version=version+1, must_change=0, temp_expires=null
          where enabled=1 and username=? and version=? and
          (verified_email=? or (username='franchuk' and verified_email is null and ?=1))
          and exists (select 1 ` + live + ')', ...credentials, email, challenge.username, challenge.version,
          email, Number(isOwner(email)), ...proof);
    // Consume the proof only if this write installed the new credentials.
    const consume = stmt(`delete from auth_email_codes where digest=? and exists
      (select 1 from auth_users where verified_email=? and username=? and salt=?)`,
      digest, email, purpose === 'register' ? name : challenge.username, credentials[0]);
    const [result] = await db.batch([update, consume]);
    if (!result.meta.changes) return purpose === 'register'
      ? fail(409, 'Не вдалося створити обліковий запис. Якщо ви вже зареєстровані, відновіть пароль.')
      : fail(400, invalidCode);
    return {status: 200, data: {ok: true, username: email}};
  }

  return async ({purpose, action, body, ip}) => {
    const email = mailbox(body?.email);
    if (!email) return fail(400, 'Вкажіть адресу з доменом @dsns.gov.ua.');
    const at = now();
    if (!await rateAllowed(ip, action, at)) return fail(429, 'Забагато спроб. Спробуйте через 15 хвилин.');
    return action === 'request' ? requestCode(purpose, email, at) : confirm(purpose, email, body, at);
  };
}
