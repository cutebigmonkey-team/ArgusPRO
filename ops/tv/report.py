"""Build the acceptance report from the reviewed catalog and browser observations."""
import json
from pathlib import Path
root = Path(__file__).resolve().parents[2]
catalog = json.loads((root/'frontend/cloud/tv-catalog.json').read_text(encoding='utf-8'))['channels']
evidence = json.loads((root/'docs/tv-browser-acceptance.json').read_text(encoding='utf-8'))
live, latest = {}, {}
for snapshot in evidence:
    for row in snapshot['rows']:
        latest[row['channel']] = row
        if row['status'] == 'LIVE': live[row['channel']] = snapshot['time']
native = {'Київ24'}
enabled = sum(bool(c['sources']) for c in catalog)
lines = [
    '# ARGUS Global Live TV — перевірка 05.11.2026', '',
    'Виправлення опубліковано на https://argusnews.online/#/tv. Локальний сайт не запускався. Основні кнопки перевірено в авторизованому ARGUS; розширену перевірку ефірів виконано тим самим опублікованим TV-модулем на тимчасовій сторінці того самого домену, без доступу до приватного Drive.', '',
    '| Показник | Результат |', '|---|---|',
    f'| Каналів-кандидатів | {len(catalog)} |',
    f'| Із налаштованим джерелом / без підтвердженого джерела | {enabled} / {len(catalog)-enabled} |',
    f'| YouTube LIVE із підтвердженим відтворенням | {len(live)} |',
    '| Офіційний iframe з підтвердженим LIVE | Київ24: після натискання Play у плеєрі мовника |',
    '| Автоматичні тести | 58 JavaScript + 8 Python, пройдено |', '',
    'LIVE у таблиці означає відтворення під час цієї перевірки, а не гарантію доступності 24/7. Сесії мовників можуть завершуватися. Плеєр перевіряє LIVE незалежно від каталогу та не підміняє ефір записом.', '',
    '## Виправлення й перевірка керування', '',
    '- Виправлено Illegal invocation у браузерних таймерах, через який зависали перемикання та кнопки.',
    '- Виправлено підтвердження LIVE, коли autoplay починається раніше за готовність API.',
    '- Виправлено джерела 24 Каналу, «Прямого», FREEДОМ, Еспресо; додано перевірені поточні сесії міжнародних каналів.',
    '- Перевірено пошук, країни, заміну каналу, вибір комірки, розкладки 1/4/9/16 і правило одного увімкненого звуку. Додано ручний вибір джерела.',
    '- Мобільний вигляд перевірено: сторінка не має горизонтального переповнення. Повноекранний запит у керованому браузері відхилено; інтерфейс показав причину. Успіх fullscreen не заявляється.', '',
    '## Обмеження', '',
    '- 5 канал: офіційний iframe прямо повідомив про блокування підключення. Джерело вимкнено. BFMTV: знайдений LIVE належав BFM2, тому його не видано за BFMTV. CNBC International також не підміняє CNBC.',
    '- WION, eNCA, TV Brasil: у цій браузерній сесії YouTube повернув відмову вбудовування. Перевірка /live не знайшла підтвердженого поточного LIVE для WION і TV Brasil. Це не доказ постійного геоблокування.',
    '- Джерела інших непідтверджених кандидатів не вигадано. Для них доступне посилання на офіційний сайт.',
    '- Фоновий моніторинг ID не активовано: YOUTUBE_API_KEY відсутній, GitHub Actions заблокований лімітом акаунта. GitHub Pages працює. Поточні candidateVideoId та каналовий resolver не гарантують безперервної автоматичної заміни всіх сесій.',
    '- TV Intelligence залишається вимкненим: права обробки, реальні провайдери й передавання у backend не підключено. Запис повних ефірів не ведеться.',
    '- Реальні збереження в Drive, природне завершення ефіру, тривалі мережеві обриви та повний 24/7 прогін у браузері ще не підтверджено.', '',
    '## Поіменний результат', '',
    '| Канал | Джерело | Результат у браузері |', '|---|---|---|',
]
for c in catalog:
    name = c['name']
    source = ', '.join(sorted({s['type'] for s in c['sources']})) or 'Не підтверджено'
    result = ('LIVE · '+live[name]) if name in live else ('LIVE у плеєрі мовника; API-статус UNKNOWN' if name in native else latest.get(name, {}).get('reason', c['reason']))
    lines.append(f"| [{name}]({c['officialUrl']}) | {source} | {result.replace('|', '/')} |")
lines += ['', 'Докази: [браузерні спостереження](tv-browser-acceptance.json), [офіційні сайти](tv-source-audit.json), [початкові LIVE](tv-live-metadata-audit.json), [додаткові джерела](tv-extra-source-audit.json), [остання перевірка недоступних ефірів](tv-final-source-check.json).', '']
(root/'docs/tv-verification.uk.md').write_text('\n'.join(lines), encoding='utf-8')
print(json.dumps({'candidates':len(catalog),'enabled':enabled,'youtubeLive':len(live),'nativeLive':len(native)},ensure_ascii=False))
