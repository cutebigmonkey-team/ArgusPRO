# ARGUS Global Live TV — перевірка 05.11.2026

Виправлення опубліковано на https://argusnews.online/#/tv. Локальний сайт не запускався. Основні кнопки перевірено в авторизованому ARGUS; розширену перевірку ефірів виконано тим самим опублікованим TV-модулем на тимчасовій сторінці того самого домену, без доступу до приватного Drive.

| Показник | Результат |
|---|---|
| Каналів-кандидатів | 58 |
| Із налаштованим джерелом / без підтвердженого джерела | 37 / 21 |
| YouTube LIVE із підтвердженим відтворенням | 33 |
| Офіційний iframe з підтвердженим LIVE | Київ24: після натискання Play у плеєрі мовника |
| Автоматичні тести | 58 JavaScript + 8 Python, пройдено |

LIVE у таблиці означає відтворення під час цієї перевірки, а не гарантію доступності 24/7. Сесії мовників можуть завершуватися. Плеєр перевіряє LIVE незалежно від каталогу та не підміняє ефір записом.

## Виправлення й перевірка керування

- Виправлено Illegal invocation у браузерних таймерах, через який зависали перемикання та кнопки.
- Виправлено підтвердження LIVE, коли autoplay починається раніше за готовність API.
- Виправлено джерела 24 Каналу, «Прямого», FREEДОМ, Еспресо; додано перевірені поточні сесії міжнародних каналів.
- Перевірено пошук, країни, заміну каналу, вибір комірки, розкладки 1/4/9/16 і правило одного увімкненого звуку. Додано ручний вибір джерела.
- Мобільний вигляд перевірено: сторінка не має горизонтального переповнення. Повноекранний запит у керованому браузері відхилено; інтерфейс показав причину. Успіх fullscreen не заявляється.

## Обмеження

- 5 канал: офіційний iframe прямо повідомив про блокування підключення. Джерело вимкнено. BFMTV: знайдений LIVE належав BFM2, тому його не видано за BFMTV. CNBC International також не підміняє CNBC.
- WION, eNCA, TV Brasil: у цій браузерній сесії YouTube повернув відмову вбудовування. Перевірка /live не знайшла підтвердженого поточного LIVE для WION і TV Brasil. Це не доказ постійного геоблокування.
- Джерела інших непідтверджених кандидатів не вигадано. Для них доступне посилання на офіційний сайт.
- Фоновий моніторинг ID не активовано: YOUTUBE_API_KEY відсутній, GitHub Actions заблокований лімітом акаунта. GitHub Pages працює. Поточні candidateVideoId та каналовий resolver не гарантують безперервної автоматичної заміни всіх сесій.
- TV Intelligence залишається вимкненим: права обробки, реальні провайдери й передавання у backend не підключено. Запис повних ефірів не ведеться.
- Реальні збереження в Drive, природне завершення ефіру, тривалі мережеві обриви та повний 24/7 прогін у браузері ще не підтверджено.

## Поіменний результат

| Канал | Джерело | Результат у браузері |
|---|---|---|
| [Суспільне Новини](https://suspilne.media/) | youtube | LIVE · 2026-11-05T15:46:09.518Z |
| [24 Канал](https://24tv.ua/online/24-kanal) | youtube | LIVE · 2026-11-05T15:46:09.518Z |
| [Еспресо](https://espreso.tv/stream/) | youtube | LIVE · 2026-11-05T15:13:12.723Z |
| [5 канал](https://www.5.ua/live) | Не підтверджено | Офіційний плеєр: статус і звук контролює мовник |
| [Київ24](https://tv.kyiv24.news/) | iframe, youtube | LIVE у плеєрі мовника; API-статус UNKNOWN |
| [Прямий](https://prm.ua/online/) | youtube | LIVE · 2026-11-05T15:46:09.518Z |
| [FREEДОМ](https://uatv.ua/) | youtube | LIVE · 2026-11-05T15:46:09.518Z |
| [Ми — Україна](https://weukraine.tv/) | youtube | LIVE · 2026-11-05T15:14:22.053Z |
| [Россия 24](https://smotrim.ru/channel/21) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Россия 1](https://smotrim.ru/channel/1) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Первый канал](https://www.1tv.ru/live) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [НТВ](https://www.ntv.ru/air/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [РЕН ТВ](https://ren.tv/live) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [РБК](https://tv.rbc.ru/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Москва 24](https://www.m24.ru/live) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [RT](https://www.rt.com/on-air/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [BBC News](https://www.bbc.com/watch-live-news/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Sky News](https://news.sky.com/watch-live) | youtube | LIVE · 2026-11-05T15:21:01.914Z |
| [Euronews](https://www.euronews.com/live) | youtube | LIVE · 2026-11-05T15:14:22.053Z |
| [Deutsche Welle](https://www.dw.com/en/live-tv/channel-english) | youtube | LIVE · 2026-11-05T15:13:12.723Z |
| [France 24](https://www.france24.com/en/live) | youtube | LIVE · 2026-11-05T15:46:52.927Z |
| [BFMTV](https://www.bfmtv.com/en-direct/) | Не підтверджено | YouTube повернув окремий канал BFM2, а не BFMTV. Дозволений вбудований LIVE BFMTV ще не підтверджено. |
| [TVP Info](https://www.tvp.info/na-zywo) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Rai News 24](https://www.rainews.it/notiziari/rainews24) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [ABC News Live](https://abcnews.go.com/Live) | youtube | LIVE · 2026-11-05T15:47:31.822Z |
| [CBS News 24/7](https://www.cbsnews.com/live/) | youtube | LIVE · 2026-11-05T15:14:22.053Z |
| [NBC News NOW](https://www.nbcnews.com/now) | youtube | LIVE · 2026-11-05T15:21:01.914Z |
| [CNN](https://www.cnn.com/live-tv) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Bloomberg TV](https://www.bloomberg.com/live) | youtube | LIVE · 2026-11-05T15:51:59.900Z |
| [CNBC](https://www.cnbc.com/live-tv/) | Не підтверджено | CNBC International не є прямим ефіром CNBC US; доступ до CNBC перевіряється на офіційному сайті |
| [LiveNOW from FOX](https://www.livenowfox.com/live) | youtube | LIVE · 2026-11-05T15:21:01.914Z |
| [CGTN](https://www.cgtn.com/tv) | youtube | LIVE · 2026-11-05T15:14:22.053Z |
| [CCTV-13](https://tv.cctv.com/live/cctv13/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Phoenix TV](https://phtv.ifeng.com/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [NDTV](https://www.ndtv.com/live) | youtube | LIVE · 2026-11-05T15:47:53.381Z |
| [WION](https://www.wionews.com/live-tv) | youtube | YouTube: мовник заборонив вбудовування; відкрийте «Офіційний ефір» |
| [India Today](https://www.indiatoday.in/livetv) | youtube | LIVE · 2026-11-05T15:18:57.419Z |
| [Times Now](https://www.timesnownews.com/live-tv) | youtube | LIVE · 2026-11-05T15:18:57.419Z |
| [News18](https://www.news18.com/livetv/) | youtube | LIVE · 2026-11-05T15:47:53.381Z |
| [Republic TV](https://www.republicworld.com/livetv) | youtube | LIVE · 2026-11-05T15:18:57.419Z |
| [NHK World-Japan](https://www3.nhk.or.jp/nhkworld/en/live/) | youtube | LIVE · 2026-11-05T15:46:52.927Z |
| [NHK News](https://www3.nhk.or.jp/news/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [NTV News](https://news.ntv.co.jp/) | youtube | LIVE · 2026-11-05T15:18:57.419Z |
| [TBS NEWS DIG](https://newsdig.tbs.co.jp/) | youtube | LIVE · 2026-11-05T15:47:53.381Z |
| [Africanews](https://www.africanews.com/live/) | youtube | LIVE · 2026-11-05T15:16:29.518Z |
| [SABC News](https://www.sabcnews.com/) | youtube | LIVE · 2026-11-05T15:47:31.822Z |
| [Channels Television](https://www.channelstv.com/live/) | youtube | LIVE · 2026-11-05T15:36:41.954Z |
| [eNCA](https://www.enca.com/) | youtube | YouTube: мовник заборонив вбудовування; відкрийте «Офіційний ефір» |
| [NTV Kenya](https://ntvkenya.co.ke/live/) | youtube | LIVE · 2026-11-05T15:16:29.518Z |
| [Citizen TV](https://www.citizen.digital/tv) | youtube | LIVE · 2026-11-05T15:47:31.822Z |
| [GloboNews](https://g1.globo.com/globonews/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [CNN Brasil](https://www.cnnbrasil.com.br/ao-vivo/) | youtube | LIVE · 2026-11-05T15:21:01.914Z |
| [BandNews TV](https://www.band.com.br/bandnews) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Record News](https://record.r7.com/record-news/) | Не підтверджено | Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка |
| [Jovem Pan News](https://jovempan.com.br/) | youtube | LIVE · 2026-11-05T15:47:53.381Z |
| [TV Brasil](https://tvbrasil.ebc.com.br/) | youtube | YouTube: мовник заборонив вбудовування; відкрийте «Офіційний ефір» |
| [Al Jazeera English](https://www.aljazeera.com/video/live) | youtube | LIVE · 2026-11-05T15:13:12.723Z |
| [TRT World](https://www.trtworld.com/live) | youtube | LIVE · 2026-11-05T15:16:29.518Z |

Докази: [браузерні спостереження](tv-browser-acceptance.json), [офіційні сайти](tv-source-audit.json), [початкові LIVE](tv-live-metadata-audit.json), [додаткові джерела](tv-extra-source-audit.json), [остання перевірка недоступних ефірів](tv-final-source-check.json).
