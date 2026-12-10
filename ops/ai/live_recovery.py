"""Resume a private journal proof without storing posts, skipping a gap, or resetting the queue."""
from dataclasses import dataclass
import re

from assessment_evidence import REPORT_WINDOW_SECONDS, verified_page
from assessment_reobservation import verified_page as verified_reobservations
from feed_journal import HEAD, MAX_REPLAY_PAGES, read_page
from live_queue import MAX_ROWS, REOBSERVED_FORMAT, descriptor
from live_selector import FORMAT, MAX_BYTES, MAX_ROWS as LEGACY_MAX_ROWS, MAX_TARGET_PAGES, page_jobs


@dataclass(frozen=True)
class Edge:
    page: dict
    parent: dict
    latest_publication: int

    def values(self):
        return (self.page['sha'], self.page['id'], self.page['first'], self.page['last'],
                self.parent['sha'], self.parent['id'], self.parent['first'], self.latest_publication)

    @classmethod
    def from_values(cls, row):
        sha, ident, first, last, parent_sha, parent_id, parent_first, latest = row
        return cls(descriptor(dict(sha=sha, id=ident, first=first, last=last)),
                   descriptor(dict(sha=parent_sha, id=parent_id, first=parent_first, last=first-1)), latest)


class RecoveryEdges:
    """The admission login can insert a verified link once, and read it by SHA."""
    table = 'argus_typesafe_private.typesafe_recovery_edge'
    columns = 'page_sha,page_id,first_seq,last_seq,parent_sha,parent_id,parent_first,latest_publication'

    def __init__(self, db):
        self.db = db
        self.window = {}
        self.low = self.high = -1

    def overlaps(self, start, end):
        return self.db.execute(
            f'SELECT 1 FROM {self.table} WHERE last_seq > %s AND last_seq <= %s LIMIT 1',
            (start, end)).fetchone() is not None

    def get(self, page):
        last = page['last']
        if not self.low <= last <= self.high:
            rows = self.db.execute(
                f'SELECT {self.columns} FROM {self.table} WHERE last_seq<=%s '
                'ORDER BY last_seq DESC LIMIT 256', (last,)).fetchall()
            self.window = {row[0]: Edge.from_values(row) for row in rows}
            self.high = last
            self.low = rows[-1][3] if len(rows) == 256 else 0
        return self.window.get(page['sha'])

    def history_targets(self, head, oldest):
        # Hints only. The consumer and selector each verify original Drive pages.
        rows = self.db.execute(
            f'SELECT {self.columns} FROM {self.table} WHERE last_seq BETWEEN %s AND %s '
            'AND latest_publication >= %s ORDER BY last_seq DESC LIMIT %s',
            (max(1, head['last']-MAX_ROWS+1), head['last'], oldest, MAX_TARGET_PAGES)).fetchall()
        return [Edge.from_values(row).page for row in rows]

    def record(self, edge):
        row = self.db.execute(
            f'INSERT INTO {self.table} ({self.columns}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) '
            'ON CONFLICT (page_sha) DO NOTHING RETURNING page_sha', edge.values()).fetchone()
        if row is None:
            stored = self.db.execute(f'SELECT {self.columns} FROM {self.table} WHERE page_sha=%s',
                                     (edge.page['sha'],)).fetchone()
            if stored is None or Edge.from_values(stored) != edge:
                raise ValueError('recovery_edge_conflict')
        if self.low <= edge.page['last'] <= self.high:
            self.window[edge.page['sha']] = edge


class SliceFull(Exception):
    pass


class SliceReader:
    def __init__(self, archive):
        self.archive = archive
        self.remaining = MAX_BYTES
        self.pages = {}
        self.verified_edges = 0

    def read_json(self, name):
        # Mutable HEAD is always live. Only immutable page bytes from this
        # bounded poll may be reused between proof and candidate selection.
        return self.archive.read_json(name)

    def read_bytes(self, name, limit):
        if not isinstance(name, str) or re.fullmatch(r'live-[a-f0-9]{64}[.]json', name) is None:
            raise ValueError('archive_scope')
        if name in self.pages:
            raw = self.pages[name]
            if len(raw) > limit:
                raise ValueError('Archive JSON is too large')
            return raw
        if self.remaining <= 0:
            raise SliceFull
        try:
            raw = self.archive.read_bytes(name, min(limit, self.remaining))
        except ValueError as exc:
            if exc.args == ('Archive JSON is too large',) and self.remaining < limit:
                raise SliceFull from None
            raise
        if raw is not None:
            if len(raw) > min(limit, self.remaining):
                raise ValueError('feed_page_size')
            self.remaining -= len(raw)
            self.pages[name] = raw
        return raw


def recover_prefix(archive, queue, edges, expected, head, activated, now, policy, model, *, meter=None):
    # A fresh capture always starts at the private writer's actual published HEAD.
    # Stored edges stand only for whole SHA-verified pages, never eligible jobs.
    meter = SliceReader(archive) if meter is None else meter
    cursor = head
    path = []
    verified = 0
    while cursor['last'] > expected['last']:
        if len(path) >= 8192:
            raise ValueError('tail_page_limit')
        if cursor['first'] <= expected['last']:
            raise ValueError('checkpoint_inside_page')
        edge = edges.get(cursor)
        if edge is None:
            try:
                page = read_page(meter, cursor)
            except SliceFull:
                return expected, {'status':'recovery_pending', 'pages_verified':verified}
            parent = descriptor(page['previous'])
            latest = max((*verified_page(page, now, max_social_age=REPORT_WINDOW_SECONDS).values(),
                          *(proof['checked_at'] for proof in verified_reobservations(page, now).values())), default=0)
            edge = Edge(descriptor(cursor), parent, latest)
            edges.record(edge)
            verified += 1
            meter.verified_edges += 1
        if edge.page != cursor or edge.parent['last'] != cursor['first']-1:
            raise ValueError('recovery_edge_conflict')
        path.append(edge)
        cursor = edge.parent
    if cursor != expected:
        raise ValueError('checkpoint_ancestry_mismatch')
    if archive.read_json(HEAD) != head:
        return expected, {'status':'recovery_pending', 'pages_verified':verified}

    # Advance only a connected prefix for which all attestations are already
    # ineligible. The ordinary selector reads and validates the remaining live tail.
    target = expected
    for edge in reversed(path):
        if edge.latest_publication >= max(activated, now-REPORT_WINDOW_SECONDS):
            break
        if edge.page['last'] - edge.page['first'] + 1 > MAX_ROWS:
            raise ValueError('tail_row_limit')
        if edge.page['last'] - expected['last'] > MAX_ROWS:
            queue.enqueue(expected, target, [], policy_sha256=policy, model_sha256=model)
            expected = target
        target = edge.page
    if target != expected:
        queue.enqueue(expected, target, [], policy_sha256=policy, model_sha256=model)
    return target, None


def reobserved_prefix(archive, meter, edges, expected, head, activated, now):
    """Select historical candidates only after a complete current ancestry proof.

    Unlike a whole-tail selection, this prefix does not suppress candidates
    superseded in later pages. Only reobserved tickets may use it: the unchanged
    consumer requires a current matching capture before reserving any budget.
    Reachable legacy candidates retain whole-tail supersession checks. A
    first-insert proof beyond the consumer's row horizon cannot be used again
    on this append-only chain. A later reobservation has its own proof.
    """
    if type(activated) is not int or type(now) is not int or not 0 < activated <= now:
        raise ValueError('invalid_activation')
    if archive.read_json(HEAD) != head:
        raise ValueError('head_changed_during_scan')
    cursor, path = head, []
    while cursor['last'] > expected['last']:
        if len(path) >= 8192:
            raise ValueError('tail_page_limit')
        if cursor['first'] <= expected['last']:
            raise ValueError('checkpoint_inside_page')
        edge = edges.get(cursor)
        if edge is None or edge.page != cursor or edge.parent['last'] != cursor['first']-1:
            raise ValueError('recovery_edge_conflict')
        path.append(edge)
        cursor = edge.parent
    if cursor != expected:
        raise ValueError('checkpoint_ancestry_mismatch')

    selected = []
    previous = expected
    historical = head['last'] - expected['last'] > LEGACY_MAX_ROWS
    for edge in reversed(path):
        count = edge.page['last'] - edge.page['first'] + 1
        if count > MAX_ROWS:
            raise ValueError('tail_row_limit')
        # Match live_egress.revalidate exactly: distance to the start of the
        # original page, including its first row. Keep the boundary reachable.
        if historical and head['last'] - edge.page['first'] + 1 <= LEGACY_MAX_ROWS:
            break
        if len(selected) >= MAX_REPLAY_PAGES or edge.page['last']-expected['last'] > MAX_ROWS:
            break
        try:
            page = read_page(meter, edge.page)
        except SliceFull:
            break
        if page['previous'] != previous or edge.parent != previous:
            raise ValueError('recovery_edge_conflict')
        selected.append(edge.page)
        previous = edge.page
        del page

    batches, seen = [], {}
    oldest = max(activated, now-REPORT_WINDOW_SECONDS)
    for target in reversed(selected):
        # Reuse bounded raw bytes, decode one page at a time, and revalidate
        # its SHA/shape before deriving bindings with an explicit proof head.
        page = read_page(meter, target)
        jobs = page_jobs(page, target, seen, oldest, now)
        if historical:
            # Retain seen across pages, including edits and reverts. Only
            # original-format proofs expire by distance. Never relabel a row.
            jobs = [(key, binding) for key, binding in jobs if binding['format'] != FORMAT]
        for _, binding in jobs:
            binding['proof_head'] = target
        batches.append((target, list(reversed(jobs))))
    if archive.read_json(HEAD) != head:
        raise ValueError('head_changed_during_scan')
    if any(binding['format'] != REOBSERVED_FORMAT for _, jobs in batches for _, binding in jobs):
        return None
    return list(reversed(batches))
