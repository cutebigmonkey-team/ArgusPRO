# Захищений локальний архів

Актуальний запуск і перенесення: [single-pc.md](single-pc.md).

API Waitress прив'язаний до 127.0.0.1:8765, PostgreSQL — до 127.0.0.1:55432.
Зовнішні origin, Host і CORS відхиляються. Тунелі не налаштовуються.
Окрема тестова БД використовує порт 8766 та users-test.sqlite3.

Власник задає логіни й ключі через Manage-Users.cmd. Логін: 3–64 латинські
літери/цифри/._-, ключ: 16–128 символів. У private/users.sqlite3 зберігаються
солі й scrypt-хеші (N=32768,r=8,p=3); пости залишаються у PostgreSQL.
Зміна ключа або вимкнення користувача анулює його попередні сеанси.
Сеанс до години, HttpOnly, SameSite=Strict cookie. Ключ не копіюється у буфер,
не записується в браузерне сховище та не повертається через API.
Усі активні користувачі бачать спільний архів. Адміністрування лише локальне.

API читає PostgreSQL окремою роллю без права запису. Вкладення потребують
сесії, підтримують byte range; HTML/SVG та інші активні файли завантажуються
як attachment із sandbox CSP. Статика обмежена вісьмома файлами оболонки.
Архів не завантажує зовнішні зображення. Ліміт входу: 20 спроб за хвилину.
Це локальна межа захисту, а не ізоляція від інших процесів власника Windows.

- POST /api/archive/login: JSON {"username":"…","key":"…"} → HttpOnly cookie.
- POST /api/archive/logout: анулює сесію.
- GET /api/archive/session: стан входу, логін, назва архіву.
- GET /api/archive/materials?q=&sample=all|demo|production&offset=0: 24 матеріали.
- GET|HEAD /api/archive/media/<sha256>?name=...&download=1: авторизовані файли.

Перевірка: python -m unittest discover -s ops/local-storage -v.
Для DB-тестів потрібна окрема argus_storage_test та ARGUS_TEST_DATABASE=1.
