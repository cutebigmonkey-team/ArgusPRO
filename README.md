# ArgusPRO — backend_argusPRO

**Нова цільова схема:** GitHub Actions → приватний Google Drive → дві сторінки
GitHub Pages (Argus і моніторинг). Без локальної БД. Реалізація й налаштування:
[cloud-drive.md](docs/cloud-drive.md). Google-акаунт ще не підключений;
код перевіряється на тестових даних. Нижче — попередня локальна збірка.


Захищений API локального архіву, імпорт пакетів у PostgreSQL,
медіасховище на диску, парсери та міграції.
Інтерфейс і сторінка входу розміщені у гілці `frontend_argusPRO`.

Інсталятор для одного ПК: [single-pc.md](docs/single-pc.md).
Вхід за індивідуальними логіном і ключем, без зовнішнього API або тунелю.

## Поточний робочий режим

- `ops/local-storage`: API тільки на 127.0.0.1, імпорт із перевіркою
  пакетів і без дублювання, схема PostgreSQL, запуск Windows.
- `ops/tool-smoke`: перевірки yt-dlp, ArchiveBox, Sherlock на GitHub.
- `backend`, `collectors`, `migrations`: наявні C++ сервер і парсери.
  Їх збережено для подальшої інтеграції; вони не є захищеним archive API.
- Frontend збирається окремо і встановлюється в `D:\argusDB\web`.
  Сам backend не компілює WASM і не розгортає Pages.

```sh
python -m unittest discover -s ops/local-storage -v
```

Тести PostgreSQL потребують `ARGUS_TEST_DATABASE=1` та окремої тестової БД;
workflow `storage-package.yml` надає її. Без цього DB-тести пропускаються.
Workflow інструментів запускається вручну, щоб не повторювати парсинг
на кожному коміті. Парсери на ПК не запускаються.

Dockerfile збирає тільки наявний C++ backend/collectors. Для його legacy
UI-сервера можна змонтувати окрему збірку у `/app/frontend/web`;
це не спосіб публікації захищеного Python API в інтернет.

Деталі: [гілки](docs/branches.md), [локальне сховище](docs/local-storage.md),
[автентифікація та запуск API](docs/protected-archive.md).
Документи старих VM/Compose розгортань у docs — історичні довідки,
вони не описують поточний локальний archive API.
