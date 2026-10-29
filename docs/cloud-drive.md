# Argus: GitHub Actions → приватний Google Drive → GitHub Pages

Нова схема не використовує PostgreSQL, локальний API, агент чи сховище на ПК.
Потрібен лише браузер. Історичну локальну збірку збережено для відкату;
новий хмарний шлях її не запускає. Старі дані не видаляються й не мігрують автоматично.

## Компоненти

- backend_argusPRO: ops/drive — перевірка пакетів і публікація у приватний Drive.
- frontend_argusPRO: frontend/cloud — Google-вхід, архів, пошук, фільтри, статистика, вкладення, моніторинг.
- Один Pages deployment містить дві окремі сторінки: / (Argus) і /monitor/.
  Це два інтерфейси на одному домені, без другого репозиторію або дублювання даних.
- Pages містить лише HTML/CSS/JS і публічні client ID / folder ID.
  Матеріали, індекси, звіти та ключі на Pages не потрапляють.
- Приватні дані браузер читає безпосередньо з Drive API після Google OAuth.
  Право читання контролює Google Drive, а не прихована кнопка чи hash-маршрут.

## Приватний формат Drive

Одна окрема папка Argus Archive у НОВОМУ обраному власником акаунті:

- media-<sha256>: незмінне вкладення; одна копія спільного файла.
- package-<package_id>.json: початкові публікації та перевірений маніфест.
- snapshot-<sha256>.json: незмінний індекс поточного стану.
- catalog.json: короткий покажчик на завершений індекс; оновлюється останнім.
- monitor.json: результат останнього завершеного запуску та дозволені метрики.

Весь ZIP перевіряється до публікації: структура, розміри, SHA-256, посилання
на вкладення, canonical_key та timestamps. Повторний package_id — no-op.
При перевпакуванні постів новіша observed_at перемагає; старіші дані не
відкочують нові. Після збою до commit каталогу попередній індекс залишається
доступним; завантажені незадіяні об'єкти можуть залишитись до ручного прибирання.
Група concurrency argus-drive-writer серіалізує записи. Не запускайте інший
записувач у ту саму папку поза цією групою.

Поточний індекс обмежений 20 МіБ і 50 000 постів. Перевищення зупиняє імпорт
без тихого обрізання; наступний масштабний етап — поділ індексу на частини.
Медіа понад 100 МіБ відкриваються через Drive; дрібніші завантажуються лише
на явну дію користувача й перевіряються за SHA-256. HTML не виконується в Argus.
Індекс і OAuth access token зберігаються лише в оперативній пам'яті вкладки;
немає localStorage, IndexedDB або локальної БД. Вихід очищає стан і blob URL.
Уже завантажену користувачем копію файла відкликання доступу не видаляє.

## Підключення нового Google-акаунта (ще не виконано)

Попередній особистий акаунт не використовується. Підключення Google Drive до
чату не є OAuth-конфігурацією цього застосунку або GitHub Actions.

1. В обраному НОВОМУ акаунті створити/вибрати Google Cloud project, увімкнути
   Google Drive API та налаштувати OAuth consent screen. Платні ресурси не потрібні.
2. Створити окремі OAuth clients у цьому project:
   - Desktop client для одноразової авторизації власника / GitHub writer.
   - Web application client для читачів, Authorized JavaScript origins:
     https://argusnews.online (або фактичний HTTPS origin поточного Pages).
3. Writer запитує тільки drive.file: файли, створені/відкриті застосунком.
   Reader запитує drive.readonly: Google технічно надає читання всіх доступних
   користувачу файлів Drive. Код запитує лише задану папку Argus, але це не
   звужує OAuth scope. Перед авторизацією власник/читач має погодитися саме
   з цим дозволом. Для зовнішніх користувачів може знадобитися Google verification.
   Це свідоме обмеження першої версії; не стверджуємо, що scope обмежений папкою.
4. Після явного вибору акаунта встановити залежності в окреме Python environment:
   python -m pip install -r ops/drive/requirements.txt
   python ops/drive/setup_owner.py --client <downloaded-desktop-client.json> --output <new-private-directory/drive-oauth.json>
   Скрипт на короткий час відкриває localhost OAuth callback, створює окрему
   приватну папку та зберігає секрет у захищеному файлі поза репозиторієм.
   Це одноразове налаштування, не локальний backend і не постійний агент.
5. У приватному репозиторії cutebigmonkey-team/ArgusPRO налаштувати:
   - Actions secret ARGUS_DRIVE_OAUTH: вміст захищеного JSON (ніколи не в чат).
   - Actions variable ARGUS_DRIVE_FOLDER_ID: ID створеної папки.
   - Actions variable ARGUS_GOOGLE_CLIENT_ID: Web OAuth client ID, НЕ Desktop.
6. Поділитися папкою лише з конкретними Google-акаунтами як Reader.
   Не вмикати Anyone with link/domain/group; writer відмовляє для таких ACL.
   Обидві сторінки мають той самий набір читачів. Різні права моніторингу
   потребуватимуть окремої папки. Редакторів, крім власника, не додавайте.
7. Виконати пробний pipeline, перевірити відмову для недозволеного акаунта,
   повторний запуск без дублікатів, файли, моніторинг та відкликання доступу.
8. Лише після цього запустити pages.yml для frontend_argusPRO:
   edition=cloud, deploy=true. Перевірити HTTPS та origin OAuth у браузері.

External OAuth у режимі Testing видає refresh token, що зазвичай закінчується
через 7 днів. До постійної роботи потрібно узгодити publishing/verification
Google, інакше доведеться повторювати авторизацію. Сам факт успішного входу
не гарантує безстрокової роботи workflow.

## Запуск та межі першої інтеграції

Існуючий workflow tool-smoke.yml, гілка backend_argusPRO, input storage=drive
делегує у drive-pipeline.yml. Це дозволяє запуск через уже наявний у main
workflow. Без Google-конфігурації запуск Drive не виконуємо.

Колектори працюють в окремому GitHub-hosted job БЕЗ Drive secrets.
Наступний job отримує лише ZIP і result.json, перевіряє їх і записує в Drive.
Публікуються обмежені, явно тестові приклади yt-dlp, ArchiveBox, Sherlock.
Моніторинг показує останній завершений запуск, не живі логи runner.
Тестова сторінка/відео та кандидати username не є повним збором соцмереж.
Існуючі C++ колектори з PostgreSQL поки не переведені на цей контракт;
їх автоматично не запускаємо і не видаємо за готовий хмарний парсинг.
Розклад ще не ввімкнено. Після перевірки сховища визначаються реальні джерела,
періодичність, ліміти та доступність з GitHub. GitHub Actions не є постійним
сервером або гарантованим способом обходу блокувань.

## Перевірки

- python -m unittest discover -s ops/drive -p 'test_*.py' -v
- frontend: node --test frontend/cloud/catalog.test.mjs
- Pages package: python ops/package_cloud.py

Офіційні джерела:
- https://developers.google.com/workspace/drive/api/guides/about-shareddrives
- https://developers.google.com/workspace/drive/api/guides/api-specific-auth
- https://developers.google.com/identity/oauth2/web/guides/use-token-model
- https://developers.google.com/identity/protocols/oauth2#expiration
- https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions
