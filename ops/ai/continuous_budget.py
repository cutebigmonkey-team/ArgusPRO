"""Account spending evidence for the protected supervisor. No model transport."""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import math
import subprocess
import tempfile
from pathlib import Path

from live_legacy_isolation import BYTE_CAP, FULL_SHA, VALID_STATES, canonical
from live_queue import integer, seal, sha

CONTEXT = 65536  # maximum default per-request context, no long-context header
PRICE = 42  # microdollars per 1,000 input tokens, all output is free
DAILY_CAP, ROLLING_CAP = 160000, 5000000
MODEL = {'model': 'jev-1.14.0', 'automatic_public_excerpts': 'argus-clean-public-excerpts-v1'}
PUBLIC_MODEL = {'model': 'jev-1.14.0', 'automatic_public_excerpts': 'argus-public-registered-posts-v2'}
MAX_CALL = (CONTEXT * PRICE + 999) // 1000


def model_for_hash(model_sha):
    """Resolve only reviewed configs; deployment never changes the active scope."""
    for model in (MODEL, PUBLIC_MODEL):
        if seal(model) == sha(model_sha):
            return dict(model)
    raise ValueError('sealed_model_changed')


def digest(data):
    return sha256(data).hexdigest()


def ledger_evidence(raw, now):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= BYTE_CAP:
        raise ValueError('ledger_size')
    doc = json.loads(raw)
    if canonical(doc) != raw or doc.get('format') != 'argus-typesafe-ledger-v1':
        raise ValueError('unexpected_ledger')
    jobs, days = doc['jobs'], doc['days']
    if not isinstance(jobs, dict) or not 2145 <= len(jobs) <= 250000 or not isinstance(days, dict):
        raise ValueError('ledger_scope')
    received = confirmed = attempts = 0
    for key, job in jobs.items():
        if not FULL_SHA.fullmatch(key) or job['status'] not in VALID_STATES:
            raise ValueError('unexpected_legacy_request')
        attempts += integer(job['attempts'], 1)
        if job['status'] == 'completed':
            result = job['result']
            if result.get('model') not in ('jev-1.13.0', 'jev-1.14.0'):
                raise ValueError('unpriced_historical_model')
            received += integer(result['usage']['input_tokens'], 0, CONTEXT)
            confirmed += 1
    requests = recorded = reserved = day_received = day_reserved = 0
    today = datetime.fromtimestamp(now, timezone.utc).date()
    for day, values in days.items():
        date = datetime.strptime(day, '%Y-%m-%d').date()
        if date.isoformat() != day or date > today:
            raise ValueError('invalid_account_day')
        requests += integer(values['requests'], 0)
        recorded += integer(values['input_tokens'], 0)
        reserved += integer(values['reserved_tokens'], 0)
        # An invocation started before midnight can finish after it.
        if date >= today - timedelta(days=1):
            day_received += values['input_tokens']
            day_reserved += values['reserved_tokens']
    if requests != attempts or recorded != received:
        raise ValueError('ledger_counter_mismatch')
    unknown = attempts - confirmed
    # Count every historical attempt without a confirmed response at full model
    # context, including retries and uncertain transfers. Retain byte reserves
    # if those give a higher bound. Entire lifetime also bounds either window.
    tokens = max(received + unknown * CONTEXT, reserved)
    day_tokens = max(day_received + unknown * CONTEXT, day_reserved)
    deadlines = {}
    for field in ('pause_until', 'next_request_at'):
        raw_value = doc.get(field, 0)
        if type(raw_value) not in (int, float) or not math.isfinite(raw_value) or not 0 <= raw_value <= 4102444799:
            raise ValueError('invalid_legacy_rate_deadline')
        deadlines[field] = math.ceil(raw_value)
    return {**deadlines, 'day_upper_micro_usd': (day_tokens * PRICE + 999) // 1000, 'ledger_sha': digest(raw), 'attempts': attempts, 'unconfirmed_attempts': unknown,
            'jobs': len(jobs), 'tokens_upper': tokens, 'upper_micro_usd': (tokens * PRICE + 999) // 1000}


def account_bounds(value, now, ledger):
    if value.get('format') != 'argus-typesafe-exclusive-account-v1':
        raise ValueError('account_evidence_missing')
    owner = sha(value['ownership_evidence_sha256'])
    sha(value['outside_ledger_evidence_sha256'])
    if not integer(value['as_of']) <= now < integer(value['valid_until']):
        raise ValueError('account_evidence_expired')
    # These are independently verified ceilings on all uses outside the old
    # ledger (including delayed/ambiguous charges). They must be explicit.
    outside_30 = integer(value['outside_rolling_upper'], 0)
    outside_day = integer(value['outside_day_upper'], 0, outside_30)
    daily = min(DAILY_CAP, integer(value['day_limit'], 1))
    rolling = min(ROLLING_CAP, integer(value['rolling_limit'], 1))
    return {'day_upper': outside_day + ledger['day_upper_micro_usd'],
            'rolling_upper': outside_30 + ledger['upper_micro_usd'], 'day_limit': daily,
            'rolling_limit': rolling, 'owner': owner, 'account_sha': seal(value)}


def make_review(head, activated, receipt, timestamp, keys, ledger, account, policy_sha):
    limits = account_bounds(account, timestamp, ledger)
    until = min(timestamp + 23 * 3600, account['valid_until'])
    if until <= timestamp + 20 or limits['day_upper'] + MAX_CALL > limits['day_limit'] or limits['rolling_upper'] + MAX_CALL > limits['rolling_limit']:
        raise ValueError('insufficient_verified_budget')
    now = datetime.fromtimestamp(timestamp, timezone.utc)
    date = lambda seconds: datetime.fromtimestamp(seconds, timezone.utc).isoformat()
    usage = seal({'ledger_sha': ledger['ledger_sha'], 'account': limits['account_sha']})
    epoch = seal([receipt, usage, policy_sha, seal(MODEL)])
    # Independent native request/token limits may be tighter than monetary caps.
    # Their outstanding usage also comes from the attested account evidence.
    fields = ('daily_req_limit', 'daily_input_limit', 'provider_req_limit', 'provider_input_limit',
              'provider_cost_limit', 'provider_req_used', 'provider_input_used', 'provider_cost_used',
              'daily_req_used', 'daily_input_used', 'min_gap_ms', 'input_per_second')
    meter = {field: integer(account['meter'][field], 0) for field in fields}
    meter.update(input_per_call=CONTEXT, cost_per_call=MAX_CALL)
    manifest = dict(format='argus-typesafe-budget-import-v1', legacy_usage_known=True,
        provider_usage_known=True, ownership_verified=True, day_utc=now.date().isoformat(),
        provider_start=date(timestamp), provider_end=date(until), legacy_sha=ledger['ledger_sha'],
        usage_attestation_sha=usage, ownership_attestation_sha=limits['owner'], epoch_sha=epoch,
        policy_sha=sha(policy_sha), model_sha=seal(MODEL), pause_until=date(max(timestamp,ledger['pause_until'])),
        next_at=date(max(timestamp,ledger['next_request_at'])), blocked_request_sha=sorted(keys), meter=meter)
    spend = dict(as_of=timestamp, usage_attestation_sha256=usage,
        rolling_30d_upper_microusd=limits['rolling_upper'], utc_day_upper_microusd=limits['day_upper'],
        rolling_30d_limit_microusd=limits['rolling_limit'], utc_day_limit_microusd=limits['day_limit'])
    review = dict(format='argus-typesafe-recurring-on-hold-v2', manifest=manifest, head=head,
                  activated_at=activated, approved_at=timestamp, spend=spend, checkpoint_receipt=receipt)
    budget = dict(format='argus-typesafe-recurring-spend-v1', epoch_sha=epoch, import_sha=seal(review),
        usage_sha=usage, as_of=timestamp, exclusive_until=until, rolling_upper=limits['rolling_upper'],
        day_upper=limits['day_upper'], rolling_cap=limits['rolling_limit'], day_cap=limits['day_limit'])
    return review, budget


def encrypt_for_oracle(plaintext, cert_der, fingerprint):
    if digest(cert_der) != sha(fingerprint) or not 256 <= len(cert_der) <= 16384:
        raise ValueError('oracle_recipient_mismatch')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'recipient.pem'
        certificate = subprocess.run(['openssl', 'x509', '-inform', 'DER', '-outform', 'PEM'],
            input=cert_der, capture_output=True, check=True, timeout=10).stdout
        path.write_bytes(certificate)
        subprocess.run(['openssl', 'x509', '-in', str(path), '-checkend', '86400', '-noout'],
                       capture_output=True, check=True, timeout=10)
        return subprocess.run(['openssl', 'cms', '-encrypt', '-binary', '-aes-256-gcm', '-outform',
            'DER', '-recip', str(path), '-keyopt', 'rsa_padding_mode:oaep', '-keyopt', 'rsa_oaep_md:sha256'],
            input=plaintext, capture_output=True, check=True, timeout=15).stdout
