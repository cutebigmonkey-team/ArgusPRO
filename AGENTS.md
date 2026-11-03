# ARGUS — контекст хмарного моніторингу

## Поточна робота над Source Discovery

Станом на 3 листопада 2026 року зміни для глобального пошуку розроблено в окремому worktree ArgusPRO-discovery, гілка `codex/source-discovery`, база backend `605747e`. Сусідня папка ArgusPRO використовується іншою роботою. Перед редагуванням перевірте git status -sb та git worktree list. Відомості про старі каталоги нижче є історичними.

- Вихідний каталог містить 643 адреси. Приватний `sources.json` може містити додаткові підтверджені адреси. Планувальник отримує їх через `collection_state.py prepare` і `catalog_scope.py`. Вибірки обох черг запускає `.github/workflows/incremental-lane.yml`.
- `ops/collect/source_discovery.py` відповідає за канонічний ID, перевірку, класифікацію і допуск. `ops/drive/social_discovery.py` тримає реєстр, стан пошуку, позиції в каталогах та серверні паузи. Ручний імпорт старого артефакту дописів не передає йому право на реєстрацію нових джерел.
- Модератор читає приватний `source-review.json` і перевіряє публічну належність та доступність конкретного матеріалу. Рішення вносять у `ops/collect/source-reviews.json` за канонічним URL із черги. Схвалення потребує полів `status=approved`, `name`, `category`, `evidence_url` та `sample_permalink`. Відхилення використовує `status=rejected` і вимикає вже додану таким шляхом адресу. Рішення застосовує серіалізований writer наступного циклу пошуку. Початкові записи з таблиці та вимкнені оператором джерела зберігають свої ID й налаштування.
- Шлях автодопуску спирається на публічний feed і матеріали того самого сайту або взаємне посилання сайту й публічного Telegram-каналу. Пошукова згадка, назва профілю чи тема матеріалу сама по собі дає лише статус review. Потік ДСНС для нових автоматичних кандидатів потребує доказу з домену ДСНС.
- `ops/collect/audit_source_discovery.py --sites 4 --output sample.json` виконує локальний обхід публічних ресурсів. Опція `--platform-checks` перевіряє по одній адресі на платформу. `--observe-sample sample.json --output latency.json` вимірює надходження нових ключів після початкового читання. `ops/drive/audit_discovered_feeds.py sample.json --output receipt.json` використовує локальний MemoryStore і справжній writer. Для цих команд потрібен Python з залежностями колекторів і дозволений доступ до публічної мережі.
- Цифри та докази цієї роботи зібрано у [звіті](docs/source-discovery-report.uk.md). Розрізняйте кількість адрес, кількість джерел із записами за добу і кількість унікальних публікацій. Точний P50/P90/P99 вимагає датованих нових записів. Порожня вибірка повертає null.

## Де працює система

Репозиторій cutebigmonkey-team/ArgusPRO поділено на гілки. У папці Argus 2 є окремі Git worktree. Перед змінами перевірте git status -sb, git log -1 і git branch -avv. Відомі локальні посилання станом на 3 листопада 2026 року:

- ArgusPRO-general-social — код колекторів і публікації. База eed5893 на origin/backend_argusPRO.
- ArgusPRO-collector-heartbeat — main, база aefc13f. Тут точка входу GitHub Actions і публічна оболонка. Кешована frontend_argusPRO — bf5b471.
- Реальний збір виконується на GitHub-hosted runners. Авторизований вебклієнт на GitHub Pages читає приватний Google Drive. C++ backend, PostgreSQL, compose та SQL-міграції є у репозиторії як окремий шлях виконання. Для перевірки хмарного моніторингу ПК користувача не потрібен.

## Шлях одного запису

1. Розклад і зовнішній таймер викликають workflow. У backend дивіться .github/workflows/incremental.yml. Планувальник читає реєстр, каталог та курсори. ops/collect/catalog_scope.py відбирає активні джерела з урахуванням черги й обмежень платформ.
2. ops/collect/run.py викликає адаптери, нормалізує UTC та ідентичності й пакує результати. Почніть з feed_history.py, telegram_history.py, youtube_history.py, source_adapters.py, browser_public.py. Політика глибини лежить у depth.json. Пошук, збори історії та погодинний потік ДСНС мають окремі завдання.
3. ops/drive/publish_incremental.py відновлює незавершений пакет під блокуванням writer. publish.py публікує архів і перевіряє ключі. collection_state.py фіксує курсор після зворотного читання. Діагностика по джерелах міститься в report.json та приватному monitor.json.
4. На main перевірте frontend/cloud/drive.mjs, catalog.mjs, workspace-data.mjs та workspace.mjs. Вкладки запитують origin general або dsns. Невизначена належність має значення unknown. Дата публікації, першого спостереження та запису в архів мають різну семантику.

## Перевірка

- Колектори: python -m unittest discover -s ops/collect. Drive: python -m unittest discover -s ops/drive. Для Windows установіть PYTHONUTF8=1 і додайте каталог відповідного набору першим у PYTHONPATH, потім ops/collect, ops/drive та ops/local-storage. В Argus 2 наявний .argus-collectors-venv. У frontend worktree запустіть node --test frontend/cloud/*.test.mjs.
- Для звірки окремого джерела зіставте source_id, URL, checked_at, статус, кількість сирих кандидатів, причини відсіву, canonical_keys, new_keys, підтверджений архів і відповідь /api/posts для належної вкладки. Окремо зафіксуйте момент фактичного рендерингу, якщо потрібна end-to-end затримка.
- Початкові докази знаходяться в батьківській папці Argus 2: ARGUS-source-health-2026-11-03.json, ARGUS-live-yield-2026-11-03.json, ARGUS-depth-2026-11-03.json та архіви .depth-artifact-*.zip. Це історичні зрізи. Перед висновками про сьогоднішній стан перевірте ревізію, час і артефакти нового хмарного запуску.
- Використовуйте налаштований каталог. Дотримуйтеся robots, авторизації, обмежень платформ і Retry-After. Production-деплой, dispatch із записом у робочий Drive і зміни розкладу потребують дозволу власника.
