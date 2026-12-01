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

## Секрети розгортання (ніколи в git / чат / логи)

| Змінна | Призначення |
|---|---|
| `ARGUS_AUTH_DATA_DIR` | Каталог з `users.json` (режим 700/600) |
| `ARGUS_SESSION_SECRET` | Підпис/секрет сесійного шару |
| `ARGUS_BOOTSTRAP_TOKEN` | Доступ до `/setup` і bootstrap API |
| `ARGUS_DRIVE_OAUTH` | JSON refresh-токена Drive **лише на сервері** |
| `ARGUS_DRIVE_FOLDER_ID` | ID приватної папки архіву |
| `ARGUS_ALLOWED_ORIGINS` | `https://argusnews.online` (+ localhost для тестів) |
| `ARGUS_AUTH_BASE_URL` | Origin auth-сервісу для `ops/package_cloud.py` / Pages |

## Задати тимчасовий пароль (ви самі вводите значення)

### Варіант A — команда (рекомендовано)

```sh
export ARGUS_AUTH_DATA_DIR=/secure/path/argus-auth   # поза репозиторієм
printf '%s' "$TEMP_PASSWORD" | node ops/password-auth/scripts/set-temp-password.mjs
```

Або інтерактивно (символи не відображаються):

```sh
ARGUS_AUTH_DATA_DIR=/secure/path/argus-auth node ops/password-auth/scripts/set-temp-password.mjs
```

### Варіант B — захищена форма на auth-сервері

1. Запустіть сервер з `ARGUS_BOOTSTRAP_TOKEN`.
2. Відкрийте `https://<auth-host>/setup`.
3. Введіть токен розгортання і тимчасовий пароль (16–128).
4. Сервер збереже лише хеш; plaintext не логиться.

## Запуск auth-сервера

```sh
export ARGUS_AUTH_DATA_DIR=/secure/path/argus-auth
export ARGUS_SESSION_SECRET=...          # довгий випадковий
export ARGUS_BOOTSTRAP_TOKEN=...         # для /setup
export ARGUS_DRIVE_OAUTH='...'           # той самий секрет writer/reader
export ARGUS_DRIVE_FOLDER_ID=...
export ARGUS_ALLOWED_ORIGINS=https://argusnews.online
node ops/password-auth/src/local-server.mjs
```

Потім у Pages workflow задайте `ARGUS_AUTH_BASE_URL=https://<auth-host>/`
(без шляху) і перепакуйте сайт.

## API

- `POST /api/auth/login` → HttpOnly cookie + `session_token` у JSON
- `POST /api/auth/logout`
- `GET /api/auth/session`
- `POST /api/auth/change-password`
- `GET /api/drive/*` — read-only proxy; без сесії 401; до зміни пароля 403

Ліміт входу: 20 спроб / хвилину на IP.

## Перевірки

```sh
node --test ops/password-auth/test/auth.test.mjs
node --check frontend/cloud/drive.mjs
node --check frontend/cloud/workspace.mjs
```
