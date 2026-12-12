# Вхід за електронною адресою та паролем

Публічний фронтенд на GitHub Pages лишається статичним. Перевірка логіна,
сесія та читання Drive для password-користувача виконуються **лише на сервері**
`ops/password-auth` (поза бандлом Pages).

Google-вхід для інших користувачів не змінюється: браузер як і раніше отримує
OAuth access token і читає Drive напряму.

## Що зберігається

- Для входу та відновлення використовується підтверджена пошта. До першої прив’язки для `Franchuk` діє лише заздалегідь погоджена адреса. Попередні логіни та внутрішні ідентифікатори залишаються чинними.
- Пароль — лише scrypt-хеш (N=32768,r=8,p=3), як у локальному `auth_store.py`.
- Тимчасовий пароль: `must_change=true`, термін 24 години.
- Після зміни пароля версія користувача зростає, попередні сесії анулюються.
- Реєстрація працівників доступна на основній сторінці входу. Після коду з пошти @dsns.gov.ua користувач вказує організацію і пароль. Для входу вводить ту саму електронну адресу. Окреме ім’я для входу створювати не потрібно. Сервер надає роль reader.
- Бойовий Worker використовує D1. Код із листа діє 15 хвилин. Зміна пароля анулює попередні сесії.

## Секрети розгортання (ніколи в git / чат / логи)

| Змінна | Де задати | Призначення |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` | GitHub Actions secrets | Deploy Worker |
| `CLOUDFLARE_ACCOUNT_ID` | GitHub Actions secrets | Deploy Worker |
| `ARGUS_SESSION_SECRET` | GitHub Actions secrets → Worker secret | Секрет сесійного шару |
| `ARGUS_BOOTSTRAP_TOKEN` | GitHub Actions secrets → Worker secret | Одноразовий доступ до `/setup` |
| `ARGUS_DRIVE_OAUTH` | GitHub Actions secrets → Worker secret | JSON refresh-токена Drive **лише на сервері** |
| `ARGUS_DRIVE_FOLDER_ID` | wrangler `[vars]` / Pages var | ID приватної папки архіву |
| `ARGUS_ALLOWED_ORIGINS` | wrangler `[vars]` | `https://argusnews.online` |
| `RESEND_API_KEY` | GitHub Actions secret або Worker secret | Ключ надсилання листів Resend |
| `RESEND_FROM` | GitHub Actions secret/variable або Worker secret | Адреса з підтвердженого домену Resend |
| `ARGUS_OWNER_RECOVERY_EMAIL` | Worker secret (за потреби) | Заміна попередньо погодженої адреси відновлення до її першої прив’язки |
| `ARGUS_AUTH_BASE_URL` | GitHub Actions variable (опційно) | Origin auth-сервісу для Pages |

Бойовий шлях: workflow `Deploy password-auth Worker` (D1 + HTTPS на
`argus-password-auth.<account>.workers.dev`). CNAME `auth.argusnews.online` на
цей workers.dev host.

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

- `POST /api/auth/login` (поле `username` містить електронну адресу або наявний логін) → HttpOnly cookie (`SameSite=None; Secure`) + `session_token` у JSON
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
