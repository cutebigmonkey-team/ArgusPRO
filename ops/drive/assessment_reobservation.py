"""Exact public captures for report-week assessment, authored only by the fenced writer.

This is distinct from the original first-insert proof. Publication timestamps
and insertion deltas are never repurposed as a current observation timestamp.
"""
from hashlib import sha256

from assessment_evidence import (
    NATIVE_MODES, SOCIAL_HOSTS, digest, epoch, exact_public_row, native_public_row,
    social_public_row,
)

FORMAT = 'argus-typesafe-public-reobservation-v1'
FIELD = 'public_reobservation_provenance'
REPORT_WINDOW_SECONDS = 7 * 24 * 60 * 60


def public_row(row):
    return (row.get('sample') is False and not row.get('internal') and not row.get('confidential')
            and row.get('visibility', 'public') == 'public'
            and row.get('source_match') != 'search_query_only'
            and not row.get('retained_text_observed_at') and not row.get('retained_date_observed_at')
            and not row.get('facebook_retained_text') and not row.get('video_analysis_text')
            and isinstance(row.get('text'), str) and bool(row['text'].strip())
            and bool(exact_public_row(row) or social_public_row(row) or native_public_row(row)))


def candidates(report, posts):
    """Intersect actual adapter captures with source receipts from this package.

    A source checked today can attest an older publication in the report week.
    No timestamp is reconstructed from archive rows, and old package receipts
    retain their actual checked/authored times on retries.
    """
    authored = epoch(report.get('archive_attempt_at'))
    if authored is None or report.get('incremental') is not True:
        return authored, {}
    receipts, excluded = {}, set()
    for source in report.get('sources') or []:
        if not isinstance(source, dict):
            continue
        platform, checked = source.get('platform'), epoch(source.get('checked_at'))
        keys = source.get('canonical_keys')
        if not isinstance(keys, list):
            continue
        keys = {key for key in keys if isinstance(key, str)}
        if (source.get('status') != 'ok' or checked is None or not 0 < checked <= authored or not isinstance(platform, str)
                or platform not in ({'telegram'} | SOCIAL_HOSTS.keys() | NATIVE_MODES.keys())):
            excluded.update(keys)
            continue
        for attempt in source.get('attempts') or []:
            if not isinstance(attempt, dict):
                continue
            if platform == 'telegram':
                if attempt.get('tool') != 'telegram_public_history':
                    continue
                offered = [(item.get('key'), epoch(item.get('published_at')))
                           for page in attempt.get('pages') or [] if isinstance(page, dict)
                           for item in page.get('candidates') or [] if isinstance(item, dict)
                           and 'reason' in item and item['reason'] is None]
            else:
                if attempt.get('status') != 'ok' or not isinstance(attempt.get('keys'), list):
                    continue
                offered = [(key, None) for key in attempt['keys']]
            for key, published in offered:
                if not isinstance(key, str) or key not in keys:
                    continue
                receipt = (source.get('source_id'), source.get('url'), platform, checked, published)
                if key in receipts and receipts[key] != receipt:
                    excluded.add(key)
                receipts[key] = receipt
    found = {}
    for post in posts:
        if not isinstance(post, dict):
            continue
        if 'sample' in post and post['sample'] is not False:
            continue
        key = post.get('canonical_key')
        if not isinstance(key, str) or key not in receipts or key in excluded:
            continue
        sid, source, platform, checked, reported_publication = receipts[key]
        published = epoch(post.get('published_at'))
        row = {**post, 'id': key, 'url': post.get('post_url'), 'sample': False}
        if (not public_row(row) or published is None
                or not 0 < published <= checked <= authored
                or authored - published > REPORT_WINDOW_SECONDS
                or (sid, source, platform) != (post.get('source_id'), post.get('source_url'), post.get('platform'))):
            continue
        body = sha256(post['text'].encode()).hexdigest()
        if platform == 'telegram':
            if reported_publication != published:
                continue
        else:
            marker = post.get('social_observation')
            if (not isinstance(marker, list) or len(marker) != 7
                    or marker[:5] != [key, platform, sid, source, post.get('post_url')]
                    or epoch(marker[5]) != published or marker[6] != body):
                continue
        evidence = (sid, source, platform, post['post_url'], body, published, checked)
        if key in found and found[key] != evidence:
            excluded.add(key)
        found[key] = evidence
    return authored, {key: value for key, value in found.items() if key not in excluded}


def bind(row, evidence):
    sid, source, platform, url, body, published, checked = evidence
    if (public_row(row) and (row.get('source_id'), row.get('source_url'), row.get('platform'),
            row.get('url'), sha256(row['text'].encode()).hexdigest(), epoch(row.get('published_at')))
            == (sid, source, platform, url, body, published)):
        return [published, checked, digest(row)]
    return None


def verified_page(page, now):
    """Call only after the immutable page's SHA and anchored ancestry are verified."""
    proof = page.get(FIELD)
    if proof is None:
        return {}
    if not isinstance(proof, dict) or set(proof) != {'format', 'authored_at', 'rows'} or proof['format'] != FORMAT:
        raise ValueError('invalid_reobservation_attestation')
    authored, entries = proof['authored_at'], proof['rows']
    if type(authored) is not int or not 0 < authored <= now or not isinstance(entries, dict):
        raise ValueError('invalid_reobservation_attestation')
    rows = {row['id']: row for row in page['items']}
    if not entries.keys() <= rows.keys():
        raise ValueError('invalid_reobservation_attestation')
    result = {}
    for key, entry in entries.items():
        row = rows[key]
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError('invalid_reobservation_attestation')
        published, checked, checksum = entry
        if (type(published) is not int or type(checked) is not int
                or not 0 < published <= checked <= authored
                or authored - published > REPORT_WINDOW_SECONDS
                or not public_row(row) or epoch(row.get('published_at')) != published or digest(row) != checksum):
            raise ValueError('invalid_reobservation_attestation')
        if now - published <= REPORT_WINDOW_SECONDS:
            result[key] = {'published_at': published, 'checked_at': checked, 'authored_at': authored}
    return result
