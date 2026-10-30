# Прототип Cloudflare: 20 джерел щогодини

Прототип перевіряє 20 різних публічних Atom-стрічок YouTube-каналів **лише з
наявного `ops/collect/sources.json`**. Відповідність ID та URL каталогу перевіряє
тест. Це метадані публікацій, а не завантаження відео або повний збір соцмереж.
Точний перелік і перевірені feed URL: `ops/cloudflare/src/sources.mjs`.

Cloudflare запускає пакет на 7-й хвилині кожної години UTC. GitHub Actions
отримує результати на 37-й хвилині; GitHub schedule може запізнюватися.
Незалежний розклад Cloudflare продовжує збір, поки Actions не працює.
Зміни зберігаються в приватному D1; доступ до HTTP API вимагає секретного токена.

Перший етап вимірювання зберігає результати в **приватних Actions artifacts**,
окремо від основного Drive-архіву. Існуючі колектори, реєстр і єдиний Drive writer
не змінюються. Це дає можливість перевірити продуктивність до змішування потоків.

## Межі й достовірність вимірювання

- 20 джерел × 24 години = максимум 480 унікальних запусків за добу.
- Три кроки: читання HTTP-стану джерела, HTTP GET, збереження результату.
  Планова витрата — 1440 кроків/добу; це оцінка, не виміряний billed counter.
- Один детермінований ID на джерело/годину. Повторний ручний запуск не створює
  додаткових інстансів. API не приймає довільні URL чи довільну дату запуску.
- 15 секунд на зовнішню відповідь, максимум 128 KiB на стрічку. HTML, 403/429,
  перенаправлення й перевищення розміру позначаються як невдалий збір.
- Немає входу в акаунти джерел, cookies, реєстрації, проксі або обходу CAPTCHA.
- Невдалий HTTP-запит повторюється лише наступної години. D1-кроки мають до
  двох повторів після технічних помилок.
- ETag / Last-Modified зменшують трафік; 304 не перетворюється на порожній пост.
- Клієнт імпорту перевіряє XML та channelId, бере до п'яти записів зі стрічки.
  Результати повертаються тільки для локально відомих catalog source ID.
- Неотримані тіла зберігаються 72 години; після цього запис має статус `expired`.
  Компактні звіти зберігаються 30 днів. Artifacts — 7 днів. Один запуск імпортера
  забирає до 480 результатів; після тривалої перерви можна повторити `collect`.
- ACK надсилається **лише після успішного завантаження artifact**. Повторні
  читання та ACK безпечні. Невалідні XML залишаються в `raw-feeds.jsonl` artifact
  для діагностики; помилки не вважаються зібраними постами.
- `wall_ms` — час HTTP-очікування, а не CPU. CPU й Workflows telemetry беруться
  окремо через Cloudflare GraphQL. Недоступні метрики мають статус `unavailable`.
  Дані провайдера можуть бути затриманими/семпльованими; сирий `stepCount` не
  можна просто підсумувати по всіх подіях як рахунок кроків.
- Cron, D1, Workers та Workflows мають спільні квоти акаунта. Платний тариф
  автоматично не вмикається. Локальний workerd не доводить місткість Free plan.

## Розгортання

1. Переконатися в Cloudflare Dashboard, що Workers plan — **Free**, і що
   доступні один Worker, один cron та одна окрема D1-база.
2. Створити **окрему** D1-базу `argus-feeds-prototype`. Не використовувати
   стару production-базу Argus. Застосувати `migrations/0001_probe.sql`.
3. Надати GitHub Actions окремий Cloudflare API token з правами, необхідними
   для розгортання Workers/Workflows та керування цією D1-базою. Обмежити акаунтом.
   Для читання аналітики — окремий токен Account Analytics Read. Видача нових
   прав потребує підтвердження власника. Секрети не зберігати у Git або чаті.
4. Додати GitHub Secrets:
   - `CLOUDFLARE_API_TOKEN` — токен розгортання;
   - `CLOUDFLARE_ACCOUNT_ID` — ID вибраного акаунта;
   - `CLOUDFLARE_ANALYTICS_TOKEN` — токен аналітики;
   - `ARGUS_CF_TOKEN` — випадковий секрет 32–128 символів для API прототипу.
5. Додати Actions Variables:
   - `ARGUS_CF_D1_DATABASE_ID` — ID нової тестової бази;
   - `ARGUS_CF_URL` — HTTPS origin розгорнутого Worker, без шляху;
   - `ARGUS_CF_PROTOTYPE_ENABLED=true` — вмикає щогодинний імпорт GitHub.
6. Код розмістити у `backend_argusPRO`. Файл
   `.github/workflows/cloudflare-prototype.yml` має бути також у **main**, бо
   GitHub виконує schedule тільки з default branch. Workflow явно checkout-ить
   backend-гілку. Новий workflow не змінює наявні workflow збору.
7. Запустити `verify`, потім `deploy`. Розгортання спочатку вимикає збір,
   встановлює `PROTOTYPE_TOKEN` через stdin, потім вмикає розклад. Якщо будь-який
   крок не вдався, останній крок увімкнення не виконується.
8. Запустити `run`, після завершення інстансів — `collect`. У звіті перевірити
   20 завершених інстансів, статуси HTTP, кількість розібраних постів, CPU,
   фактичні події Workflows. Повторний `run` тієї самої години має створити 0.

`verify` та періодичний імпорт не вимагають Drive OAuth. При відсутніх секретах
збір не можна вважати розгорнутим або перевіреним у Cloudflare.

## Перевірка за 24 години

Порівняти 480 очікуваних запусків із завершеними, окремо врахувати `scheduled`,
`workflow_error`, `restricted`, `oversized`, `expired`, `invalid_feed` і 304.
Перевірити CPU p50/p99 і `exceededResources`, usage кроків у Workflows Dashboard,
розмір D1 та затримки імпорту. На Free плані виміряні CPU/usage мають залишатися
нижчими за квоти з резервом. До отримання цього звіту не збільшувати кількість
джерел і не називати 1440 прогнозованих кроків фактичним споживанням.

Щоб зупинити: запустити mode=`pause` (вимикає Cloudflare collection), потім
встановити `ARGUS_CF_PROTOTYPE_ENABLED=false` (вимикає імпорт Actions).
Вже запущені інстанси можуть завершитися. Дані при паузі не видаляються.

## Локальна перевірка

З `ops/cloudflare`: `pnpm install --frozen-lockfile --ignore-scripts`,
`node --test test/*.test.mjs`, `pnpm exec wrangler deploy --dry-run`.
З кореня backend: `python -m unittest discover -s ops/cloudflare/test -p 'test_*.py' -v`.

Для opt-in інтеграційного тесту використати новий каталог `--persist-to`,
застосувати локальну D1 migration та запустити `wrangler dev --local --ip
127.0.0.1 --port 8788` з тим самим persist path, `COLLECTION_ENABLED=true` і
тестовим `PROTOTYPE_TOKEN`, наведеним у `test/local_integration.py`.
Після цього виконати `python ops/cloudflare/test/local_integration.py`.
Тестовий токен призначений лише для localhost, його не можна розгортати.

Офіційні джерела:
- https://developers.cloudflare.com/workflows/reference/limits/
- https://developers.cloudflare.com/workflows/reference/pricing/
- https://developers.cloudflare.com/workflows/build/workers-api/
- https://developers.cloudflare.com/workflows/observability/metrics-analytics/
- https://developers.cloudflare.com/analytics/graphql-api/tutorials/querying-workers-metrics/
