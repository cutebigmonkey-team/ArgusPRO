"""Derive a public excerpt locally, or use the existing exact-version human review."""
import datetime as dt
import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from drive_store import encoded
from assessment_evidence import exact_public_row, native_public_row, public_https, social_public_row

RESTRICTED = re.compile(r'для\s+службового\s+користування|конфіденційно|цілком\s+таємно|не\s+для\s+(?:поширення|оприлюднення)|(?:api[_ -]?key|password|bearer)\s*[:=]', re.I)


def content_hash(item):
    return hashlib.sha256(encoded(item)).hexdigest()


def approved_text(item, policy, now):
    if RESTRICTED.search(str(item.get('text', ''))) or item.get('confidential') or item.get('internal'):
        return None
    approval = policy.get('publications', {}).get(item['id'], {})
    if item.get('sample') or item.get('capture_mode') == 'search_preview' or item.get('text_may_be_truncated'):
        return None
    if approval.get('content_sha256') != content_hash(item): return None
    if approval.get('classification') != 'public_nonpersonal' or approval.get('approved') is not True:
        return None
    if not approval.get('reviewer') or not approval.get('reviewed_at'): return None
    try:
        expires = dt.datetime.fromisoformat(approval['expires_at'].replace('Z', '+00:00'))
        reviewed = dt.datetime.fromisoformat(approval['reviewed_at'].replace('Z', '+00:00'))
        if not expires.tzinfo or not reviewed.tzinfo or expires.timestamp() <= now or reviewed.timestamp() > now: return None
    except (KeyError, ValueError, TypeError): return None
    text = approval.get('text')
    if not isinstance(text, str) or not text.strip(): return None
    # Secondary guard only; human review of names/locations/sensitive details
    # is still required. Never pretend regex is a complete PII detector.
    if re.search(r'https?://|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?:\+?\d[\s().-]*){9,}|(?:api[_ -]?key|bearer|password)\s*[:=]', text, re.I):
        return None
    return text


AUTO_FORMAT = 'argus-clean-public-excerpts-v1'
PUBLIC_FORMAT = 'argus-public-registered-posts-v2'
AUTOMATIC_FORMATS = frozenset((AUTO_FORMAT, PUBLIC_FORMAT))
_CREDENTIAL_FIELD = re.compile(
    r'(?:token|(?:access|refresh|id|auth)[_-]?token|signature|sig|credentials?'
    r'|authorization|auth|session(?:[_-]?id)?|(?:client[_-]?)?secret|password'
    r'|api[_-]?key|(?:x-amz|x-goog)-(?:credential|signature|security-token))', re.I)
_CREDENTIAL_TEXT = re.compile(
    r'\bauthorization\s*:\s*(?:bearer|basic)\s+\S+'
    r'|\bbearer\s+[A-Za-z0-9._~+/=-]{8,}'
    r'|\b(?:api[_ -]?key|password|client[_ -]?secret|access[_ -]?token|refresh[_ -]?token)'
    r'[\"\']?\s*[:=]\s*[\"\']?\S+'
    r'|-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----'
    r'|\b(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}'
    r'|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b', re.I)
_TEXT_URL = re.compile(r'https?://[^\s<>\"\'«»]+', re.I)


def credential_url(value):
    """Recognize URL authentication; ordinary article/tracking queries are fine."""
    try:
        url = urlsplit(value)
        return (url.username is not None or url.password is not None
                or any(_CREDENTIAL_FIELD.fullmatch(key) for key, _ in parse_qsl(url.query)))
    except (TypeError, ValueError):
        return True


def public_registered_text(item):
    """Return only the exact body of an attested, registered public publication.

    The caller separately verifies the immutable writer proof and private source
    registry before this selection and again before transport. Public reporting
    may contain names, dates, places, links, criticism and quotations; none of
    those make it a private record. This explicit v2 scope never changes v1.
    """
    text = item.get('text')
    if (item.get('sample') is not False or item.get('internal') or item.get('confidential')
            or item.get('visibility', 'public') != 'public' or not item.get('source_id')
            or item.get('source_match') == 'search_query_only'
            or item.get('text_may_be_truncated') or item.get('capture_mode') == 'search_preview'
            or item.get('published_at_is_estimated') or item.get('video_analysis_text')
            or item.get('facebook_retained_text') or item.get('retained_text_observed_at')
            or not isinstance(text, str) or not 1 <= len(text) <= 16000
            or not text.strip() or RESTRICTED.search(text) or _CREDENTIAL_TEXT.search(text)
            or any(credential_url(match.group().rstrip('.,;:!?)]}')) for match in _TEXT_URL.finditer(text))):
        return None
    # Keep the producer's supported platform/reader, canonical identity and
    # publisher checks. A public profile or a search result alone is insufficient.
    if not (exact_public_row(item) or social_public_row(item) or native_public_row(item)):
        return None
    for value in (item.get('url'), item.get('source_url')):
        url = public_https(value)
        if url is None or credential_url(value):
            return None
    # No reconstruction, name removal, whitespace rewriting or silent truncation.
    # Request serialization applies the independent byte cap before reservation.
    return text

# Accept complete public statements with known subjects, verbs and objects.
# Full matching retains sentence meaning and cannot copy a free-form name,
# address, unit, identifier, date or operational location into a request.
_PUBLIC_STATEMENTS = tuple(re.compile(pattern, re.I)
    for pattern in (
        r'(?:Рятувальники|Вогнеборці|Пожежники) (?:ліквідували|локалізували|загасили) (?:пожежу|займання|загоряння)',
        r'(?:Пожежу|Займання|Загоряння) (?:ліквідовано|локалізовано|загашено)',
        r'(?:Рятувальники|Фахівці ДСНС) (?:провели|організували) (?:навчання|профілактичний захід|заняття з пожежної безпеки)',
        r'(?:Рятувальна операція|Пошукова операція) (?:завершена|завершилась|завершилася)',
        r'(?:Рятувальні роботи|Пошукові роботи|Навчання) (?:завершено|завершені|завершилися)',
        r'(?:Причину|Причини) (?:пожежі|займання|загоряння) (?:з’ясовують|встановлюють|встановлюються)',
        r'(?:Дотримуйтеся|Дотримуйтесь) правил (?:пожежної безпеки|безпеки на воді)',
        r'Не залишайте (?:дітей без нагляду|без нагляду увімкнені електроприлади)',
        r'(?:Спасатели|Пожарные) (?:потушили|ликвидировали|локализовали) (?:пожар|возгорание)',
        r'(?:Пожар|Очаг возгорания) (?:потушен|ликвидирован|локализован)',
        r'(?:Спасательная операция|Поисковая операция) завершена',
        r'Соблюдайте правила (?:пожарной безопасности|безопасности на воде)',
        r'(?:Firefighters|Fire crews) (?:extinguished|contained) (?:the|a) fire',
        r'(?:The rescue operation|The search) (?:has ended|is complete|was completed)',
        r'Follow (?:fire|water) safety rules',
    ))


# Non-operational public safety and civic education prose can vary freely
# within these terms. No names, locations, quantities, movements or timings.
# Keep negations and qualifiers in the actual sentence sent to the model.
_EDUCATION_TOPICS = frozenset("""
    безпека безпеки безпеку безпекою профілактика профілактики профілактику
    навчання навчань навчанні підготовка підготовки підготовку
    запобігання обізнаність обізнаності відповідальність
    безопасность безопасности профилактика профилактики профилактику
    обучение обучения подготовка подготовки предупреждение
    safety prevention preparedness education training awareness
""".split())
_EDUCATION_WORDS = _EDUCATION_TOPICS | frozenset("""
    пожежна пожежної пожежну пожежною пожежі пожежам надзвичайним ситуаціям
    цивільного захисту цивільний захист громадська громадської громадську
    важлива важливі важливо важливий підвищує підвищують підвищення рівень
    покращує допомагає допомагають зменшує зменшити ризик ризики небезпеку
    запобігти уникнути правила правил правилами дотримання дотримуватися
    практичні практичних практичне знання знань навички навичок
    громадян населення мешканців дітей дорослих школярів родин людей усіх
    потребує потребують більше уваги додаткової спільної роботи
    кожен кожна кожному кожного це є сприяє та й і а але або на до від для
    з із у в за не лише також має мають бути щоб як про під час
    пожарная пожарной пожарную защита защиты гражданской гражданская
    важна важны важно помогают помогает снижает снизить риск риски правила
    правил соблюдение соблюдать избежать практические знания знаний навыки
    населения граждан детей взрослых всех требует требуют больше внимания
    в во и но или для от у не только также это быть чтобы на как
    fire public civil protection community health emergency emergencies
    disaster disasters hazards risk risks injuries safer safe practice practical
    families adults children everyone residents people volunteers communities
    guidance guidelines recommendations skills knowledge important essential
    improves improve builds build reduces reduce prevents prevent protects
    protect helps help needs need more attention and or but not all only
    can to for the of in a an is are by with from should be follow rules
""".split())


# These incidental civilian event details can accompany an excerpt. Keep this
# grammar closed so a correction, attribution or sensitive detail anywhere in
# the article still sends the whole item to review.
_CIVIC_CONTEXT = tuple(re.compile(pattern, re.I) for pattern in (
    r'(?:Participants|Residents|Students|Children) (?:asked questions|received informational leaflets|took part in the discussion)',
    r'(?:The event|The workshop|The session) (?:was open to the public|included a discussion)',
    r'(?:Учасники|Учні|Діти|Мешканці) (?:ставили запитання|отримали інформаційні матеріали|долучилися до обговорення)',
    r'(?:Участники|Ученики|Дети|Жители) (?:задавали вопросы|получили информационные материалы|приняли участие в обсуждении)',
))


def education_sentence(sentence):
    words = sentence.split()
    lower = [word.lower() for word in words]
    return (len(words) >= 3 and bool(_EDUCATION_TOPICS.intersection(lower))
            and all(word in _EDUCATION_WORDS for word in lower)
            and all(word.islower() for word in words[1:]))


# Context may describe a civilian education event in free word order. Its
# vocabulary is closed, because accepting arbitrary surrounding prose would
# lose the archive's whole-publication sensitive-content guard. Negation,
# contrast, quotations, corrections and attribution are outside this grammar.
_CIVIL_CONTEXT_WORDS = (_EDUCATION_WORDS - set("""
    а але не лише щоб як но только чтобы как but not only should
""".split())) | frozenset("""
    рятувальники освітяни педагоги вчителі батьки фахівці волонтери учні
    діти школярі родини учасники учасниці мешканці організатори разом
    провели підготували організували відвідали обговорили розглянули
    виконували виконали вправи завдання навчальні практичні спільні
    ставили запитання обмінялися досвідом отримали інформаційні матеріали
    пам’ятки листівки зустріч зустрічі заняття занять занятті заходу
    захід взяли участь працювали групах групи розбирали приклади
    побуті побутових повсякденних ситуацій вдома родинами
    тематичний тематичні відкритий відкритому відкритого пояснювали
    teachers parents students participants educators organisers organizers
    discussed attended prepared organized hosted workshops workshop sessions
    session event took part shared experiences asked questions received
    leaflets materials activities exercises worked together groups families
    practical examples household home everyday learning discussed prevention
    учителя родители участники ученики дети организаторы провели обсудили
    занятия занятии встречу встречи вопросы задавали получили материалы
    работали группах упражнения задания практические примеры поделились опытом
""".split())

# Select only a complete paragraph of standalone public instructions. Never
# extract a statement of fact, a substring of a sentence, or a quoted claim
# from this broader class of mixed documents.
_GUIDANCE = re.compile(
    r'(?:Дотримуйтеся|Дотримуйтесь) правил (?:пожежної безпеки|безпеки на воді)'
    r'|Не залишайте (?:дітей без нагляду|без нагляду увімкнені електроприлади)'
    r'|Соблюдайте правила (?:пожарной безопасности|безопасности на воде)'
    r'|(?:Обговоріть|Повторіть|Вивчайте) (?:з дітьми |з родиною )?правила '
    r'(?:пожежної безпеки|безпечної поведінки (?:на воді|вдома|у побуті))'
    r'|(?:Обсудите|Повторите|Изучайте) (?:с детьми |с семьёй )?правила '
    r'(?:пожарной безопасности|безопасного поведения (?:на воде|дома))'
    r'|(?:Review|Discuss|Learn) (?:fire|water|home) safety rules(?: with (?:children|your family))?'
    r'|Follow (?:fire|water) safety rules', re.I)


_LAYOUT_SPACE = r'[ \t\u00a0\u202f]'
_GUIDANCE_HEADING = r'(?:Правила' + _LAYOUT_SPACE + r'+(?:безпеки|безопасности)|Safety' + _LAYOUT_SPACE + r'+rules):'
# A flattened feed can retain a section boundary as a heading plus bullet.
# Require the heading at the start of a line or after sentence punctuation.
_INLINE_GUIDANCE = re.compile(r'(?:^|(?<=[.!])' + _LAYOUT_SPACE + r'+)' + _GUIDANCE_HEADING
                              + _LAYOUT_SPACE + r'+[•–-]' + _LAYOUT_SPACE + r'+')


_INLINE_SENTENCE = re.compile(r'[^.!?]+[.!?](?=$|' + _LAYOUT_SPACE + r')')


def civic_sections(text):
    for line in text.replace('\r\n', '\n').split('\n'):
        line = line.strip(' \t\u00a0\u202f')
        inline = _INLINE_GUIDANCE.search(line)
        if not inline:
            yield line
            continue
        # Preserve and validate the text on both sides of the headed advice.
        rest = line[inline.end():]
        end = 0
        while match := _INLINE_SENTENCE.match(rest, end):
            sentence = re.sub(_LAYOUT_SPACE + '+', ' ', match.group()).lstrip(' ')
            if not sentence.endswith(('.', '!')) or not _GUIDANCE.fullmatch(sentence[:-1]):
                break
            end = match.end()
        if not end:
            yield line  # The unconsumed heading and punctuation require review.
            continue
        yield line[:inline.start()]
        yield rest[:end]
        yield rest[end:]


def civic_guidance_paragraph(text):
    excerpt = None
    for part in civic_sections(text):
        part = part.strip(' \t\u00a0\u202f')
        if not part:
            continue
        original = re.sub(r'^[•–-]' + _LAYOUT_SPACE + r'+', '', part)
        normalized = re.sub(_LAYOUT_SPACE + '+', ' ', original)
        if re.fullmatch(_GUIDANCE_HEADING, normalized):
            continue
        sentences = re.split(r'(?<=[.!]) +', normalized)
        if len(sentences) <= 3 and all(
                sentence.endswith(('.', '!')) and _GUIDANCE.fullmatch(sentence[:-1])
                for sentence in sentences):
            if excerpt is None:
                excerpt = original
            continue
        for sentence in sentences:
            if not re.fullmatch(r"[^\W\d_]+(?:[’'][^\W\d_]+)*(?:(?:,? +| +[—–] +)[^\W\d_]+(?:[’'][^\W\d_]+)*)*[.!]", sentence):
                return None
            words = re.findall(r"[^\W\d_]+(?:[’'][^\W\d_]+)*", sentence)
            if (not all(word.lower().replace("'", "’") in _CIVIL_CONTEXT_WORDS for word in words)
                    or any(not word.islower() for word in words[1:])):
                return None
    return excerpt


def registered_source(item, catalog):
    if not isinstance(catalog, dict) or not isinstance(catalog.get('sources'), list):
        raise ValueError('source_catalog_unavailable')
    matches = [source for source in catalog['sources'] if isinstance(source, dict)
               and source.get('id') == item.get('source_id')]
    return (len(matches) == 1 and matches[0].get('enabled', True) is True
            and (matches[0].get('url'), matches[0].get('platform')) == (item.get('source_url'), item.get('platform')))


def automatic_text(item, config):
    if config.get('automatic_public_excerpts') == PUBLIC_FORMAT:
        return public_registered_text(item)
    if config.get('automatic_public_excerpts') != AUTO_FORMAT:
        return None
    text = item.get('text')
    if (item.get('sample') is not False or item.get('internal') or item.get('confidential')
            or item.get('visibility', 'public') != 'public' or not item.get('source_id')
            or item.get('text_may_be_truncated') or item.get('capture_mode') == 'search_preview'
            or item.get('source_match') == 'search_query_only' or item.get('published_at_is_estimated')
            or item.get('video_analysis_text') or item.get('facebook_retained_text')
            or item.get('retained_text_observed_at') or not isinstance(text, str) or not 1 <= len(text) <= 16000):
        return None
    # Validate the entire input before selecting a contiguous excerpt.
    # Unknown, mixed or ambiguous content stays available for manual review.
    if RESTRICTED.search(text):
        return None
    excerpt = civic_guidance_paragraph(text)
    if excerpt is not None:
        return excerpt
    text = unicodedata.normalize('NFC', text).replace("'", "’").replace('ʼ', '’')
    # The closed statement grammar already collapses ordinary horizontal
    # whitespace. Apply the same equivalence to the two nonbreaking spaces
    # used by copied public feeds. Do not remove punctuation, identifiers,
    # links, control characters or any other content from the input.
    text = re.sub(r'[\u00a0\u202f]', ' ', text)
    if any(not (c.isalpha() or c in ' .,!?-’\r\n\t') for c in text):
        return None
    sentences = re.findall(r'[^.!?\n]+[.!?]?|[.!?]', text)
    accepted = []
    run = []
    for sentence in sentences:
        sentence = ' '.join(sentence.split())
        if not sentence:
            continue
        words = sentence.rstrip('.!?')
        if education_sentence(words) or any(pattern.fullmatch(words) for pattern in _PUBLIC_STATEMENTS):
            if len(run) < 3:
                run.append(sentence)
            if len(run) > len(accepted):
                accepted = run.copy()
        elif any(pattern.fullmatch(words) for pattern in _CIVIC_CONTEXT):
            run = []
        else:
            return None
    return ' '.join(accepted) if accepted else None
