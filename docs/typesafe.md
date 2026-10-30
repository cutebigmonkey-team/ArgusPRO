# TypeSafe у хмарному ARGUS

Інтеграція доповнює чинну схему GitHub Actions → приватний Google Drive →
argusnews.online. У цьому режимі немає PostgreSQL: `catalog.json` і snapshots
є чинним архівом. Результати зберігаються в тому самому приватному сховищі,
окремо від файлів колекторів. Код колекторів і їхні workflow не змінено.

## Перевірений API (30.10.2026)

Офіційні джерела:
- https://docs.typesafe.ai/api/system-one
- https://docs.typesafe.ai/api/list-models
- https://docs.typesafe.ai/api/errors
- https://docs.typesafe.ai/models
- https://docs.typesafe.ai/primitives/choice
- https://docs.typesafe.ai/primitives/noul

`GET https://api.typesafe.ai/v1/models` перевіряє доступні акаунту моделі;
`POST /v1/systemone` приймає UTF-8 JSON `{model,state,questions}` із Bearer auth.
Jev 1.14.0 і 1.13.0 підтримують текст; `jev-latest` зараз указує на 1.14.0.
Інтеграція фіксує `jev-1.14.0` і записує модель відповіді. Choice повертає
`choice`, `confidence`, `probabilities`; Noul — `noul` (ймовірність 0..1).
Score доступний, але інтеграція не використовує його. Це не chat-completions API.

Контекст: 64k на запит / 32k на запитання; тіло ≤32 MiB, вкладеність ≤64,
без BOM/NaN/Infinity. Тут тіло обмежено 24 000 UTF-8 байтів, без обрізання,
без експериментальних images/long-context. Задокументована ціна — $0.042 за
мільйон input tokens; output безплатний. Перевіряти ціну перед зміною моделі.
RPS/TPS залежать від організації; їх треба перенести з консолі в конфігурацію.

## Налаштування

Існуючий ключ — тільки repository secret `TYPESAFE_API_KEY`.
У frontend, артефактах Pages, policy та логах ключа немає.
Workflow `typesafe-analysis.yml`, `check_models=true` робить лише GET моделей.

`ARGUS_TYPESAFE_CONFIG` — repository variable, наприклад:

```json
{"model":"jev-1.14.0","concurrency":2,"max_posts":50,"requests_per_second":1,"tokens_per_second":1000,"daily_requests":100,"daily_input_tokens":100000}
```

Вартість обмежена консервативним резервом input tokens (UTF-8 байти запиту),
кількістю спроб і розміром пакетів. Реальні usage зберігаються окремо.
Невідомі/невдалі запити не повертають резерв у бюджет. Ціна в sidecar — оцінка,
не банківський ліміт; бюджет у консолі постачальника налаштовується окремо.

Після merge backend-коду workflow має бути присутній також у default branch
`main`, інакше GitHub cron не працює. Main-диспетчер checkout-ить
`backend_argusPRO`. Усі запускі використовують чинну concurrency group
`argus-drive-writer`. Не запускати другий незалежний writer цими файлами:
Drive API не забезпечує транзакційного compare-and-swap.
`ARGUS_TYPESAFE_ENABLED=true` дозволяє погодинний запуск. Спочатку вимкнено.

## Дозволені тексти

Відсутність дозволу означає `blocked_privacy`, навіть для публічного URL.
Публічний текст також може містити персональні дані. Ключ не є дозволом
на передавання всього архіву. Regex — додатковий бар'єр, не повний PII-фільтр.

Власник архіву створює `typesafe-policy.json` у **тій самій приватній папці**:

```json
{
  "publications": {
    "canonical-post-id": {
      "approved": true,
      "classification": "public_nonpersonal",
      "content_sha256": "SHA256 канонічного JSON повного запису архіву",
      "text": "Перевірена знеособлена версія тексту без службових даних",
      "reviewer": "ідентифікатор відповідального",
      "reviewed_at": "2026-10-30T12:00:00Z",
      "expires_at": "2026-11-30T12:00:00Z"
    }
  },
  "report_requests": []
}
```

Fingerprint обчислює `worker.content_hash(item)`; секрети чи інші додаткові
поля не включати в policy. Модель отримує **лише поле text із дозволу**,
не оригінальний запис, імена авторів, URL, медіа, коментарі чи OAuth-дані.
Зміна запису, закінчення строку або відкликання дозволу блокує повторне
використання результату на наступному backend-запуску. Пошукові прев'ю,
демо та явно обрізані тексти не надсилаються.

## Надійність

`typesafe-ledger-v1.json` містить durable cache за SHA256 payload+версія правил,
денні бюджети й стан спроб. Checkpoint записується до HTTP. Кеш не залежить
від publication ID: однаковий дозволений payload не оплачується повторно.
`429/529` → відкладений retry з exponential backoff, jitter і Retry-After,
максимум чотири спроби. `401/403` зупиняють поточний пакет. Інші 4xx — failed.
Timeout, невизначені 5xx, неправильний JSON або обірваний inflight → uncertain:
оператор перевіряє білінг перед ручним скиданням job; exactly-once на HTTP без
документованого idempotency key гарантувати неможливо. Inflight не повторюється.
Групи ≤4 обробляються асинхронно; rate gate обмежує початок запитів за RPS/TPS.

Вихід: immutable `typesafe-<hash>.json`, останнім записується
`typesafe-catalog.json`. Він прив'язаний до SHA256 вихідного snapshot.
Frontend перевіряє обидві контрольні суми й відкидає застарілий результат.
Недоступність аналітики не блокує стрічку, архів чи колектори.
20 MiB — чинний ліміт JSON Drive-архіву; переповнення явно завершує job
помилкою, не обрізає результати. Перед масштабуванням потрібні shards/retention.

## Довідки

Оригінальні `daily.html` та `zvit.html` не змінено. Runtime очищає всі
демонстраційні значення до показу, зберігає CSS, заголовки й структуру елементів.
Підставляються SQL-статистика та дослівні уривки з посиланнями. Відсутні поля —
`— [перевірити]`. Немає генерації подій, висновків, кількості інцидентів чи reach.
Тональність — ставлення до ДСНС; трагедія сама по собі не є критикою ДСНС.
Низька впевненість не зараховується в нейтральні. Резонанс — лише сигнал із
тексту, не підтверджена подія або кількість взаємодій. Українські оцінки треба
валідувати на власній вибірці (документація вказує кращу якість англійською).

SQLite `:memory:` використовується лише в backend як SQL-двигун для поточного
snapshot; нового постійного сховища немає. Пресети today/24h/48h/7d/30d/all
та перетини platform/region/official обчислюються на час backend-запуску.
Today — Europe/Kyiv. Custom діапазон можна додати до `report_requests` із
timezone-aware `from`, `to`, `platform`, `region`, `dsns`; він з'явиться після
наступного запуску. Browser не обчислює показники довідки самостійно.

Попередній перегляд дозволяє редагувати лише поля даних. Перемикання режиму
не скидає правки. Затвердження завантажує JSON зі знімком HTML, параметрами,
джерелами, часом та переліком незаповнених полів; це локальне затвердження,
не серверний електронний підпис. Поточний readonly Google OAuth не змінюється;
чернетки існують лише в сеансі та стираються при виході.

## Перевірки

```sh
python -m unittest discover -s ops/ai -v
python -m unittest discover -s ops/drive -v
node --test frontend/cloud/*.test.mjs
```

Rollback: вимкнути `ARGUS_TYPESAFE_ENABLED`; видаляти вихідний архів не треба.
Frontend без sidecar працює як раніше і явно показує відсутність оцінок.
