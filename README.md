# ArgusPRO — frontend_argusPRO

Інтерфейс Argus, сторінка входу та збірка публічної оболонки.
Backend, PostgreSQL, імпорт і парсери розміщені у гілці `backend_argusPRO`.

## Збірка

```sh
docker run --rm -v "$PWD:/src" -w /src emscripten/emsdk:4.0.12 sh -c 'emcmake cmake -S frontend -B frontend/build -DCMAKE_BUILD_TYPE=Release -DARGUS_ARCHIVE_SHELL=ON && cmake --build frontend/build --parallel 2'
python ops/package_archive.py
```

Пакет: `build-archive-shell/shell.zip`. Розпакуйте сім файлів у
`D:\argusDB\web`; API та ключ налаштовуються з backend-гілки.
Для перегляду відкрийте `D:\argusDB\Open-Argus.cmd`.

Вхід використовує випадковий ключ і серверну HttpOnly сесію.
Лише `127.0.0.1` підтримує поточний API. На публічному домені кнопка входу
відкриває локальну сторінку входу. Ключ вводиться тільки на локальному origin
і не передається публічному сайту. API потрібно запустити через Open-Argus.cmd.
Сторінка сама по собі не робить статичні ресурси приватними.
Історичні демо-сторінки та fixtures збережені у вихідному коді,
але fixtures не потрапляють у пакет або Pages.

Деталі: [гілки й публікація](docs/branches.md),
[API та запуск](docs/protected-archive.md).
