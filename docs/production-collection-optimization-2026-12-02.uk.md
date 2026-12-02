# Production Collection Optimization — 2026-12-02

## 1. Стабільний deployment і rollback

| | |
| --- | --- |
| Active Hostless | `556b7b3a1aa39e61f6c1de5c5d989c5bb6827d5a` (`6b10068de4378e0c9fa3ff82`) |
| Optimization commit (git) | `870adb406ba4a68e68f23f6e11f6871d94e9c6a7` — promote blocked until `hostless auth login` |
| Safe rollback | `556b7b3` → deeper `24aaacbf` |
| MODE | `fallback` |
| Oracle light-http | live; token pinned; TikTok embed usable=2 verified post-fix |
| Hostless RAM | ~170–184 MiB process / container peak < 690 MiB з 768 MiB |
| Children | max 1–2 |

Деталі: `ops/crawlee-cloud/light-http/DEPLOY_ROLLBACK.md`.

## 2. Покриття за вікном логів (~останні хвилини Hostless)

З `hostless logs --limit 200` (червовані імена подій):

| Платформа | Старти lane | У пакеті archive | new_posts | Статус |
| --- | ---: | ---: | ---: | --- |
| telegram | 12 | 9 | 130 | ok |
| youtube | 2 | 1–2 | 17 (окремий пакет) | ok |
| facebook | 5 | 8 | 0 | collection_failed → Oracle |
| instagram | 2 | — | — | перевіряється; публічний HTML обмежений |
| rss / mailru | 3 | 1 | 0 new / 3 verified | ok |
| rutube | 2 | 1 | 0 | no_public_posts (частина live URL) |
| tiktok | 1 | 1 | 0 | collection_failed до оновлення Oracle |
| x / vk / ok / threads | мало/нема в зрізі | — | — | див. обмеження нижче |

`drive_delivery_verified=true` (journal) підтверджено в тому ж вікні.

Повний аудит 5/30/60 хв по `schedule_coverage.overdue_*` з’явиться після деплою Hostless зі змінами `schedule_store.metrics` + emit у `continuous.py`. На `556b7b3` цього сигналу ще немає.

## 3. Причини прострочених перевірок

1. Каталог ~1195 джерел, Instagram ~628 — без ротації IG забирає regular-слоти.
2. Free Hostless: 0.25 vCPU, 1–2 child, claim concurrency 1 (хмарний batch до 4).
3. Ціль 300 с на **всі** джерела математично не досяжна на Free: навіть 2 перевірки/с потребують ~10 хв на повний обхід.
4. Memory `warn` зрізає browser/telegram слоти.
5. Facebook/IG/VK часто `collection_failed` / login-wall / SPA без публічного HTML.

## 4–6. Оптимізації (реалізовано в дереві)

- Lane rotation: `priority-social` (x/ok/tiktok/threads/rutube) + окремий `instagram` + `cloud-browser`.
- `schedule_coverage` emit раз на хвилину з `overdue_5m/30m/60m` по платформах.
- Oracle cheerio-light: JSON-LD, RSS/Atom, TikTok embed `__FRONTITY_CONNECT_STATE__`, X `__NEXT_DATA__` syndication, VK wall/RSS rewrite, FB mbasic, OK topics.
- Строгий `_is_usable_publication`: login-wall / profile OG / порожні відповіді ≠ пости.
- `public_comments` нормалізуються в `cloud_provider_chain`.
- Windowed replay: тест без дублікатів і втрат ID між вікнами.

## 7–9. Обмежений публічний доступ (не 100%)

| Платформа | Публічний шлях | Межа |
| --- | --- | --- |
| Telegram / YouTube / RSS | native HTML/Atom | основний yield |
| TikTok | public embed state | **підтверджено usable>0 на Oracle після оновлення** |
| X | syndication `__NEXT_DATA__` | rate-limit 429; без акаунта |
| Facebook | mbasic | cookie consent / login chrome → часто 0 |
| Instagram / Threads | HTML | login-wall; OG-профіль відхиляється |
| VK / OK | wall/topics/RSS | сучасний m.vk SPA без постів у HTML |
| RuTube | JSON-LD/native | live URL інколи `no_public_posts` |
| WhatsApp | — | немає перевіреного публічного читання |

Коментарі: витягуються лише коли розмічені в JSON-LD / HTML; порожній список ≠ фейковий успіх.

## 10. Windowed replay

`test_windowed_bootstrap_preserves_ids_without_duplicates` і
`test_windowed_bootstrap_survives_verified_replay_byte_cap` — OK.

## 11. Drive / UI

У production-логах: `package_staged` → `drive_delivery_verified` → `archive_verified` з `new_posts=130` (telegram) у зрізі. UI читає той самий Drive journal.

## 12. Порівняння до / після (чесно)

| Платформа | До (556b7b3 зріз) | Після оптимізації (код + Oracle) |
| --- | --- | --- |
| telegram | new_posts високі, ok | без регресії (тести continuous OK) |
| youtube | ok, verified posts | без регресії |
| rss/mailru | ok | без регресії |
| facebook | 8× collection_failed, 0 posts | Oracle mbasic/JSON-LD; **часто досі 0** (consent) |
| instagram | lane є, публічних постів мало | OG/login відхиляються свідомо |
| tiktok | collection_failed / 0 | **Oracle usable=2–3** на публічному embed |
| x | майже не в зрізі | парсер NEXT_DATA готовий; live 429 |
| vk | failed | SPA/HTML обмежено; RSS rewrite додано |
| ok | мало | topics parser; без гарантії |
| threads | не в allowlist за замовч. | додано в default allow; доступ обмежений |
| rutube | no_public_posts на частині | без фальшивих постів |

**Не стверджуємо 100% покриття.** Наступний Hostless deploy підтягне lane rotation + coverage metrics; виконувати лише якщо немає регресії (цю гілку вже прогнано unit-тестами).
