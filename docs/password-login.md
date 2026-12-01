# Вхід за логіном (Franchuk) без Google

Публічний фронтенд на GitHub Pages лишається статичним. Перевірка логіна,
сесія та читання Drive для password-користувача виконуються **лише на сервері**
`ops/password-auth` (поза бандлом Pages).

Google-вхід для інших користувачів не змінюється: браузер як і раніше отримує
OAuth access token і читає Drive напряму.

## Що зберігається

- Один обліковий запис `Franchuk` / `franchuk` **без email**.
- Пароль — лише scrypt-хеш (N=32768,r=8,p=3), як у локальному `auth_store.py`.
- Тимчасовий пароль: `must_change=true`, термін 24 години.
- Після зміни пароля версія користувача зростає, попередні сесії анулюються.
- Публічної реєстрації немає.
- Бойове сховище — Postgres (`DATABASE_URL` від Cursor Apps). Обліковий запис і
  `temp_expires` переживають рестарт.

## Секрети розгортання (ніколи в git / чат / логи)

| Змінна | Де задати | Призначення |
|---|---|---|
| `ARGUS_SESSION_SECRET` | Cursor App Secrets для `ops/password-auth` | Секрет сесійного шару |
| `ARGUS_BOOTSTRAP_TOKEN` | Cursor App Secrets | Одноразовий доступ до `/setup` |
| `ARGUS_DRIVE_OAUTH` | Cursor App Secrets | JSON refresh-токена Drive **лише на сервері** |
| `ARGUS_DRIVE_FOLDER_ID` | Cursor App Secrets | ID приватної папки архіву |
| `ARGUS_ALLOWED_ORIGINS` | Cursor App Secrets / env | `https://argusnews.online` |
| `ARGUS_AUTH_BASE_URL` | GitHub Actions variable репозиторію | Origin auth-сервісу для Pages (`https://auth.argusnews.online`) |
| `DATABASE_URL` | Cursor Apps (авто) | Postgres; не оголошувати вручну |

`ops/package_cloud.py` за замовчуванням ставить `authBaseUrl=https://auth.argusnews.online`
(порожня Actions-змінна теж дає цей дефолт). Щоб вимкнути кнопку логіна: `ARGUS_AUTH_BASE_URL=off`.

## DNS

`auth.argusnews.online` має вказувати на HTTPS origin auth-сервісу (CNAME на
Cursor App host), а не на GitHub Pages.

## Задати тимчасовий пароль (ви самі вводите значення)

Одноразово після деплою:

1. Відкрийте `https://auth.argusnews.online/setup` (або HTTPS origin auth-сервісу).
2. Введіть `ARGUS_BOOTSTRAP_TOKEN` і тимчасовий пароль (16–128).
3. Сервер збереже лише хеш і **назавжди вимкне** `/setup`.
4. Увійдіть на https://argusnews.online як `Franchuk` → одразу «Створіть новий пароль».

Локальний CLI (не для бою з Postgres):

```sh
export ARGUS_AUTH_DATA_DIR=/secure/path/argus-auth
printf '%s' "$TEMP_PASSWORD" | node ops/password-auth/scripts/set-temp-password.mjs
```

## API

- `POST /api/auth/login` → HttpOnly cookie (`SameSite=None; Secure`) + `session_token` у JSON
- `POST /api/auth/logout`
- `GET /api/auth/session`
- `POST /api/auth/change-password`
- `GET /api/drive/*` — read-only proxy; без сесії 401; до зміни пароля 403
- `GET|POST /setup` / bootstrap — лише до першого успішного використання

Ліміт входу: 20 спроб / хвилину на IP.

## Перевірки

```sh
cd ops/password-auth && npm test
node --check frontend/cloud/drive.mjs
node --check frontend/cloud/workspace.mjs
```
