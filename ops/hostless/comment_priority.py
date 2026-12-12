"""Queue and catalog hints only. Never copy reply text into the index."""
import re
import unicodedata

_AGENCY = re.compile(
    r'(?<![\w.])(?:'
    r'(?:гу|у)?д[сc][нh][сc](?:у|_?україни|ів(?:ець|ц\w{1,4}|к\w{1,4})|ни(?:к\w{0,3}|ц\w{1,3}))?|'
    r'д\. ?с\. ?н\. ?с|(?:гу)?гсчс(?:у|_?украины|ник\w{0,3})?|мчс украины|'
    r'(?:державн\w{1,2} |держ)служб\w{1,2}(?: україни)? (?:з|із) (?:питань )?(?:надзвичайних ситуацій|нс)|'
    r'(?:государственн\w{2} |гос)служб\w{1,2} по (?:чрезвычайным ситуациям|чс) украины|'
    r'(?:государственн\w{2} |гос)служб\w{1,2} украины по (?:чрезвычайным ситуациям|чс)|'
    r'(?:state emergency service|ses) (?:of )?ukraine|ukrainian state emergency service|'
    r'dsns(?:_?(?:ukraine|ua|official|telegram)|\.gov\.ua)?|sesu_ua|гу_дснс'
    r')(?!\w)(?! (?:рф|росії|россии|беларуси|білорусі|казахстана)\b)')
_ROLE = (r'(?:голов[аиіоу]|головою|очільник\w{0,3}|керівництв\w{1,2}|керівник\w{0,3}|'
         r'начальник\w{0,3}|глав[аыеу]|главой|руководств\w{1,2}|руководител\w{1,3}|'
         r'head|chief|leadership)')
_SERVICE = r'(?:(?:гу |у )?д[сc][нh][сc]|гсчс|dsns|державної служби україни з надзвичайних ситуацій)'
_OFFICE = re.compile(rf'\b(?:{_ROLE} (?:of (?:the )?)?{_SERVICE}|'
                     rf'{_SERVICE}(?: україни)?[ ,:–—-]+(?:її |його |их )?{_ROLE})\b')
# Full names work on their own. A bare surname requires service context.
_NAMES = (
    (r'андр(?:[іе]й|[іе][яю]|ієм|еем)|andr(?:ii|iy|ei|ey)', r'даник|danyk|danik'),
    (r'віталі(?:й|я|ю|єм)|витали(?:й|я|ю|ем)|vital(?:ii|iy|y)', r'м[иі]ронюк|m[yi]ron[yi]uk'),
    (r'володимир(?:а|у|ом|ові)?|владимир(?:а|у|ом)?|volodymyr|vladimir', r'демчук|demchuk'),
    (r'олексі(?:й|я|ю|єм)|алексе(?:й|я|ю|ем)|oleks(?:ii|iy)|alex(?:ei|ey)', r'м[іи]гр[іи]н|m[yi][gh]rin'),
    (r'роман(?:а|у|ом|ові)?|roman', r'примуш|prymush|primush'),
)
_END = r'(?:а|у|ом|ем|ові|еві|е)?'
_SURNAME = re.compile(r'\b(?:' + '|'.join(last for _, last in _NAMES) + ')' + _END + r'\b')
_FULL = re.compile(r'\b(?:' + '|'.join(
    rf'(?:{first})[ _-]+(?:{last}){_END}|(?:{last}){_END}[ _-]+(?:{first})'
    for first, last in _NAMES) + r')\b')
_GAPS = re.compile(r'[\u00ad\u200b-\u200d\ufeff]')
_URL = re.compile(r'https?://[^\s<>]+')
_OFFICIAL = re.compile(r'https?://(?:[a-z0-9-]+\.)*dsns\.gov\.ua(?:[/?#]|$)|'
                       r'https?://(?:www\.)?(?:threads\.(?:net|com)/@dsns_ukraine|'
                       r'instagram\.com/dsns_ukraine|t\.me/dsns_telegram|x\.com/sesu_ua|'
                       r'facebook\.com/dsns\.gov\.ua|tiktok\.com/@dsns_official)(?:[/?#]|$)')


def _clean(value):
    if not isinstance(value, str):
        return ''
    value = _GAPS.sub('', unicodedata.normalize('NFC', value).lower())
    return ' '.join(_URL.sub(lambda m: ' dsns ' if _OFFICIAL.match(m[0]) else ' ', value).split())


_STAFF = '(?:працівни|співробітни|рятувальни|пожежни|речни|представни|інспектор|психолог|прес-?офіцер|прес-секретар|офіцер|фахів|парамедик|піротехнік|воді[йя]|сапер|фельдшер|начальни|очільни|голова|керівни|диспетчер|сотрудни|спасател|пожарн|представител|пресс-секретар)[а-яіїєёґ]{0,9}'
_VERB = '(?:сказа|кажуть|каже|говори|розпові|розказа|поясни|заяви|вислови|прокоментува|зазначи|наголоси|повідоми|зверну|поділи|написа|відпові|розповіда|поясню|заявля|коменту|рассказа|объясни|отмети|сообщи|прокомментирова)[а-яіїєёґ]{0,8}'
_STATEMENT = "(?:інтерв[’‘ʼ'`]?ю|интервью|брифінг|брифинг|словами|слова|коментар|висловлювання|вислів|заява|звернення|виступ|цитата|комментарий|заявление)"
_SPEAKER = (rf'\b(?:{_STAFF}(?: (?:гу|управління|служби|підрозділу|частини|загону)){{0,3}} '
            rf'{_SERVICE}|дснсів[а-яіїє]{{1,5}})\b')
_GAP = r'[^.!?;:]{0,48}'
_STAFF_SPEECH = re.compile(
    rf'{_SPEAKER}{_GAP}\b{_VERB}\b|'
    rf'{_SPEAKER}[^.!?;:]{{0,35}}: *[«“"„]|'
    rf'\b(?:{_VERB}|{_STATEMENT})\b{_GAP}{_SPEAKER}|'
    rf'\b{_SERVICE} *: *{_STAFF}\b{_GAP}\b{_VERB}\b')


def staff_statement(text):
    body = _clean(text)
    return bool(_AGENCY.search(body) and _STAFF_SPEECH.search(body))


def topic_priority(text, context=''):
    """2 for leadership, 1 for direct mentions of the service, 0 otherwise."""
    body = _clean(text)
    agency = _AGENCY.search(body)
    if _FULL.search(body) or (_SURNAME.search(body) and (agency or _AGENCY.search(_clean(context)))):
        return 2
    if agency and _OFFICE.search(body):
        return 2
    return 1 if agency else 0


def page_priority(rows):
    """Optional routing hint, scoped by platform so a mixed page is not mislabeled."""
    result = {}
    for row in rows:
        platform = row.get('platform')
        level = topic_priority(row.get('text'), row.get('post_text'))
        if platform != 'reddit' and (row.get('staff_statement') or staff_statement(row.get('post_text'))):
            level = max(level, 1)
        if platform and level > result.get(platform, 0):
            result[platform] = level
    return result
