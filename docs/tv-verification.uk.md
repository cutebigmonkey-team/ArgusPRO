# ARGUS Global Live TV — звіт перевірки 05.11.2026

Модуль опубліковано на https://argusnews.online/#/tv через чинну гілку gh-pages. Перевірку виконано на робочому сайті 05.11.2026. Локальний вебсервер не потрібен.

| Показник | Результат |
|---|---:|
| Каналів у каталозі | 58 |
| Офіційних сайтів успішно прочитано | 37 |
| YouTube-ідентичностей підтверджено посиланнями мовників | 28 |
| Каналів із джерелом у каталозі / без джерела | 29 / 29 |
| Реальний LIVE перевірено на офіційному сайті мовлення | 1 — Суспільне Новини |
| Відтворення підтверджено всередині ARGUS | Суспільне Новини, 16:45–16:47 Київ |
| Відмова YouTube у вбудовуванні | Sky News та Еспресо: код 150 у цій сесії |
| Автоматичні тести | 55 JavaScript + 8 Python, усі пройшли |

21 перевірка сайтів не завершилася читанням сторінки: 11 мережевих збоїв, 4 HTTP-помилки, 4 недоступних robots.txt і 2 заборони robots.txt. Це не доказ OFFLINE і не геодіагностика. Підтвердження ідентичності YouTube також не гарантує дозволу на вбудовування чи цілодобового ефіру.

## Що реалізовано

TV Wall 1/4/9/16, пошук за країною/мовою/назвою, обране, переміщення і заміна каналів, звук одного каналу, повноекранний режим, збережені конфігурації, локальні налаштування та окреме збереження в особистому Google Drive. Плеєри YouTube, HLS, DASH та офіційні iframe мають кероване завершення. Є обмежений exponential backoff, перевірка завершених сесій, відмова від записів і непідтвердженого LIVE.

Хмарний маршрут інтегровано в C++/WASM; заглушку для cloud `/tv` замінено. Зміни CSP дозволяють офіційні YouTube-плеєри; бібліотеки hls.js і Shaka постачаються з ліцензіями. Успішно скомпільовано 39 C++-файлів і перевірено пакування статичних ресурсів.

## Що ще не активовано / не перевірено

- Перевірено кнопки розкладок 1/4/9/16, пошук, фільтр України, вибір комірки та заміну каналу на робочому сайті. Помилку Illegal invocation у браузерних таймерах виправлено й покрито регресійним тестом. Мобільний вигляд, повноекранний режим, збереження реальних налаштувань у Drive, тривалі обриви та природне завершення LIVE ще не пройшли повну браузерну перевірку.
- Фоновий workflow готовий, але розклад і запис у Drive не активовано. `YOUTUBE_API_KEY` у перевіреному середовищі відсутній. Браузерний каналовий LIVE-плеєр не потребує цього ключа; хмарна перевірка ID потребує.
- HLS/DASH/iframe-адаптери реалізовано; жодне виявлене raw-HLS джерело не увімкнено без окремого підтвердження права інтеграції. Каталог містить 29 YouTube-джерел: 28 ідентичностей отримано автоматично та CNBC International підтверджено окремим посиланням CNBC. Наявність джерела не означає активного ефіру. Для 24 Каналу YouTube показав майбутню трансляцію, а не поточний LIVE.
- TV Intelligence має обробку дозволених текстових фрагментів, адаптер коротких кліпів Whisper, переклад через підключуваний провайдер, ключові слова, часові позначки й дедуплікацію. Реальні права обробки, провайдери та передавання в чинний backend ще не підключено. У всіх 58 каналів обробка вимкнена. Повні ефіри не записуються.

GitHub Actions заблокований лімітом акаунта; публікацію готових файлів виконано через чинний GitHub Pages. Це опублікований TV-інтерфейс із підтвердженим відтворенням одного LIVE, але не підтверджена система 24/7 для всіх 58 каналів.

## Поіменний каталог

| Канал | Регіон | Перевірка офіційного сайту | Джерело для плеєра |
|---|---|---|---|
| [Суспільне Новини](https://suspilne.media/) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [24 Канал](https://24tv.ua/online/24-kanal) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [Еспресо](https://espreso.tv/) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [5 канал](https://www.5.ua/live) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [Київ24](https://tv.kyiv24.news/) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [Прямий](https://prm.ua/online/) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [FREEДОМ](https://uatv.ua/) | Україна | ROBOTS_DENIED | Не підтверджено |
| [Ми — Україна](https://weukraine.tv/) | Україна | PAGE_OK | YouTube, ідентичність підтверджено |
| [Россия 24](https://smotrim.ru/channel/21) | Росія | CHECK_FAILED | Не підтверджено |
| [Россия 1](https://smotrim.ru/channel/1) | Росія | CHECK_FAILED | Не підтверджено |
| [Первый канал](https://www.1tv.ru/live) | Росія | CHECK_FAILED | Не підтверджено |
| [НТВ](https://www.ntv.ru/air/) | Росія | CHECK_FAILED | Не підтверджено |
| [РЕН ТВ](https://ren.tv/live) | Росія | CHECK_FAILED | Не підтверджено |
| [РБК](https://tv.rbc.ru/) | Росія | CHECK_FAILED | Не підтверджено |
| [Москва 24](https://www.m24.ru/live) | Росія | CHECK_FAILED | Не підтверджено |
| [RT](https://www.rt.com/on-air/) | Росія | CHECK_FAILED | Не підтверджено |
| [BBC News](https://www.bbc.com/watch-live-news/) | Європа | PAGE_OK | Не підтверджено |
| [Sky News](https://news.sky.com/watch-live) | Європа | PAGE_OK | YouTube, ідентичність підтверджено |
| [Euronews](https://www.euronews.com/live) | Європа | PAGE_OK | YouTube, ідентичність підтверджено |
| [Deutsche Welle](https://www.dw.com/en/live-tv/channel-english) | Європа | PAGE_OK | YouTube, ідентичність підтверджено |
| [France 24](https://www.france24.com/en/live) | Європа | ROBOTS_DENIED | Не підтверджено |
| [BFMTV](https://www.bfmtv.com/en-direct/) | Європа | PAGE_OK | YouTube, ідентичність підтверджено |
| [TVP Info](https://www.tvp.info/na-zywo) | Європа | HTTP_ERROR | Не підтверджено |
| [Rai News 24](https://www.rainews.it/notiziari/rainews24) | Європа | PAGE_OK | Не підтверджено |
| [ABC News Live](https://abcnews.go.com/Live) | США | PAGE_OK | Не підтверджено |
| [CBS News 24/7](https://www.cbsnews.com/live/) | США | PAGE_OK | YouTube, ідентичність підтверджено |
| [NBC News NOW](https://www.nbcnews.com/now) | США | PAGE_OK | YouTube, ідентичність підтверджено |
| [CNN](https://www.cnn.com/live-tv) | США | CHECK_FAILED | Не підтверджено |
| [Bloomberg TV](https://www.bloomberg.com/live) | США | HTTP_ERROR | Не підтверджено |
| [CNBC](https://www.cnbc.com/live-tv/) | США | PAGE_OK | YouTube, ідентичність підтверджено |
| [LiveNOW from FOX](https://www.livenowfox.com/live) | США | PAGE_OK | YouTube, ідентичність підтверджено |
| [CGTN](https://www.cgtn.com/tv) | Китай | PAGE_OK | YouTube, ідентичність підтверджено |
| [CCTV-13](https://tv.cctv.com/live/cctv13/) | Китай | CHECK_FAILED | Не підтверджено |
| [Phoenix TV](https://phtv.ifeng.com/) | Китай | CHECK_FAILED | Не підтверджено |
| [NDTV](https://www.ndtv.com/live) | Індія | ROBOTS_UNAVAILABLE | Не підтверджено |
| [WION](https://www.wionews.com/live-tv) | Індія | ROBOTS_UNAVAILABLE | Не підтверджено |
| [India Today](https://www.indiatoday.in/livetv) | Індія | PAGE_OK | YouTube, ідентичність підтверджено |
| [Times Now](https://www.timesnownews.com/live-tv) | Індія | PAGE_OK | YouTube, ідентичність підтверджено |
| [News18](https://www.news18.com/livetv/) | Індія | ROBOTS_UNAVAILABLE | Не підтверджено |
| [Republic TV](https://www.republicworld.com/livetv) | Індія | PAGE_OK | YouTube, ідентичність підтверджено |
| [NHK World-Japan](https://www3.nhk.or.jp/nhkworld/en/live/) | Японія | PAGE_OK | Не підтверджено |
| [NHK News](https://www3.nhk.or.jp/news/) | Японія | PAGE_OK | Не підтверджено |
| [NTV News](https://news.ntv.co.jp/) | Японія | PAGE_OK | YouTube, ідентичність підтверджено |
| [TBS NEWS DIG](https://newsdig.tbs.co.jp/) | Японія | PAGE_OK | Не підтверджено |
| [Africanews](https://www.africanews.com/live/) | Африка | PAGE_OK | YouTube, ідентичність підтверджено |
| [SABC News](https://www.sabcnews.com/) | Африка | ROBOTS_UNAVAILABLE | Не підтверджено |
| [Channels Television](https://www.channelstv.com/live/) | Африка | PAGE_OK | YouTube, ідентичність підтверджено |
| [eNCA](https://www.enca.com/) | Африка | PAGE_OK | YouTube, ідентичність підтверджено |
| [NTV Kenya](https://ntvkenya.co.ke/live/) | Африка | PAGE_OK | YouTube, ідентичність підтверджено |
| [Citizen TV](https://www.citizen.digital/tv) | Африка | PAGE_OK | Не підтверджено |
| [GloboNews](https://g1.globo.com/globonews/) | Бразилія | PAGE_OK | Не підтверджено |
| [CNN Brasil](https://www.cnnbrasil.com.br/ao-vivo/) | Бразилія | PAGE_OK | YouTube, ідентичність підтверджено |
| [BandNews TV](https://www.band.com.br/bandnews) | Бразилія | HTTP_ERROR | Не підтверджено |
| [Record News](https://record.r7.com/record-news/) | Бразилія | HTTP_ERROR | Не підтверджено |
| [Jovem Pan News](https://jovempan.com.br/) | Бразилія | PAGE_OK | YouTube, ідентичність підтверджено |
| [TV Brasil](https://tvbrasil.ebc.com.br/) | Бразилія | PAGE_OK | YouTube, ідентичність підтверджено |
| [Al Jazeera English](https://www.aljazeera.com/video/live) | Міжнародні | PAGE_OK | YouTube, ідентичність підтверджено |
| [TRT World](https://www.trtworld.com/live) | Міжнародні | PAGE_OK | YouTube, ідентичність підтверджено |

Детальні первинні результати: [сайти](tv-source-audit.json), [YouTube](tv-youtube-audit.json), [архітектура та випуск](global-live-tv.md).
