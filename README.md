# ArgusPRO — frontend_argusPRO

**Головний інтерфейс:** `/`; **архів:** `/archive/`; **моніторинг:** `/monitor/`.
Актуальна збірка та межі хмарних розділів: [cloud-workspace.md](docs/cloud-workspace.md).

**Нова цільова схема:** GitHub Actions → приватний Google Drive → дві сторінки
GitHub Pages (Argus і моніторинг). Без локальної БД. Реалізація й налаштування:
[cloud-drive.md](docs/cloud-drive.md). Google-акаунт ще не підключений;
код перевіряється на тестових даних. Нижче — попередня локальна збірка.


Інтерфейс Argus, сторінка входу та збірка публічної оболонки.
Backend, PostgreSQL, імпорт і парсери розміщені у гілці `backend_argusPRO`.

## Збірка

```sh
docker run --rm -v "$PWD:/src" -w /src emscripten/emsdk:4.0.12 sh -c 'emcmake cmake -S frontend -B frontend/build -DCMAKE_BUILD_TYPE=Release -DARGUS_ARCHIVE_SHELL=ON && cmake --build frontend/build --parallel 2'
python ops/package_archive.py
```

Пакет: `build-archive-shell/shell.zip`. Розпакуйте вісім файлів у
`D:\argusDB\web`; API та користувачі налаштовуються з backend-гілки.
Для перегляду відкрийте `D:\argusDB\Open-Argus.cmd`.

Вхід використовує індивідуальний логін, заданий власником ключ та серверну HttpOnly сесію.
Лише `127.0.0.1` підтримує поточний API. На публічному домені введення
ключа вимкнене до підключення
віддаленого API. Сторінка сама по собі не робить статичні ресурси приватними.
Історичні демо-сторінки та fixtures збережені у вихідному коді,
але fixtures не потрапляють у пакет або Pages.

Деталі: [гілки й публікація](docs/branches.md),
[API та запуск](docs/protected-archive.md).
