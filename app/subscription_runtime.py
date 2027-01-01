import hashlib
import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse

import key_pool_store


DEFAULT_HWID_HEADER_NAMES = ('X-HWID', 'X-Router-HWID', 'X-Device-ID')
DEFAULT_SUBSCRIPTION_USER_AGENT = 'v2rayN/6.45'
LEGACY_DEFAULT_SUBSCRIPTION_USER_AGENTS = frozenset(('v2rayN/9.99',))
DEFAULT_SUBSCRIPTION_FALLBACK_PROXY_URLS = (
    'socks5h://127.0.0.1:10811',
    'socks5h://127.0.0.1:10813',
)
REMNAWAVE_HWID_PATTERN = re.compile(r'^[A-Za-z0-9=-]{10,64}$')
PROTOCOL_SUBSCRIPTION_SOURCE = {
    'vless2': 'vless',
}
AUTO_SYNC_MIN_PREVIOUS_KEYS = 20
AUTO_SYNC_MIN_RETAINED_KEYS = 5
AUTO_SYNC_MIN_RETAINED_RATIO = 0.25


class SubscriptionSnapshotError(ValueError):
    """Raised before a subscription snapshot is allowed to replace managed keys."""


class SuspiciousSubscriptionShrink(SubscriptionSnapshotError):
    """Raised when a fetched snapshot would destructively shrink managed keys."""


def effective_subscription_user_agent(value):
    """Upgrade only shipped legacy defaults while preserving custom user agents."""
    value = str(value or '').strip()
    return DEFAULT_SUBSCRIPTION_USER_AGENT if value in LEGACY_DEFAULT_SUBSCRIPTION_USER_AGENTS else value


def normalize_subscription_hwid(value):
    """Keep compatible HWIDs unchanged and derive a stable valid ID otherwise."""
    value = str(value or '').strip()
    if not value or REMNAWAVE_HWID_PATTERN.fullmatch(value):
        return value
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def normalize_subscription_proxy_urls(values):
    result = []
    for value in values or ():
        value = str(value or '').strip()
        if value and value not in result:
            result.append(value)
    return tuple(result)


def subscription_request_error_summary(exc):
    """Describe a failed request without persisting its URL, query or HWID."""
    status_code = getattr(getattr(exc, 'response', None), 'status_code', 0)
    try:
        status_code = int(status_code or 0)
    except (TypeError, ValueError):
        status_code = 0
    if status_code:
        return f'HTTP {status_code}'
    error_name = type(exc).__name__.casefold()
    if 'timeout' in error_name:
        return 'request timed out'
    if 'connection' in error_name:
        return 'connection failed'
    return 'request failed'


def subscription_request_is_transient(exc, requests_module):
    status_code = getattr(getattr(exc, 'response', None), 'status_code', 0)
    return isinstance(exc, (requests_module.Timeout, requests_module.ConnectionError)) or status_code in (
        429, 500, 502, 503, 504,
    )


def fetch_subscription_text(
    requests_module,
    request_url,
    request_headers,
    *,
    max_bytes,
    attempts=2,
    fallback_proxy_urls=(),
    direct_first=True,
    sleep_provider=time.sleep,
):
    """Fetch a bounded body direct-first, then through bounded local fallbacks."""
    attempts = max(1, int(attempts or 1))
    fallback_proxy_urls = normalize_subscription_proxy_urls(fallback_proxy_urls)
    if fallback_proxy_urls:
        proxy_routes = ((None,) if direct_first else ()) + fallback_proxy_urls
    else:
        proxy_routes = (None,) * attempts if direct_first else ()
    if not proxy_routes:
        raise ValueError('subscription request has no routes')
    session = requests_module.Session()
    try:
        session.trust_env = False
        for attempt, proxy_url in enumerate(proxy_routes):
            response = None
            try:
                proxies = {'http': proxy_url, 'https': proxy_url} if proxy_url else None
                response = session.get(
                    request_url,
                    headers=dict(request_headers or {}),
                    stream=True,
                    timeout=(5, 15),
                    proxies=proxies,
                )
                response.raise_for_status()
                content_length = response.headers.get('Content-Length')
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise ValueError('subscription response is too large')
                    except (TypeError, ValueError):
                        raise ValueError('subscription response is too large')
                chunks = []
                total = 0
                for chunk in response.iter_content(chunk_size=16384, decode_unicode=False):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError('subscription response is too large')
                    chunks.append(chunk)
                encoding = response.encoding or 'utf-8'
                return b''.join(chunks).decode(encoding, errors='replace').strip()
            except requests_module.RequestException as exc:
                retryable = subscription_request_is_transient(exc, requests_module)
                if attempt + 1 >= len(proxy_routes) or not retryable:
                    raise
                sleep_provider(0.5 * (attempt + 1))
            finally:
                if response is not None:
                    response.close()
    finally:
        session.close()


def subscription_sync_shrink_is_suspicious(
    previous_managed_keys,
    fetched_keys,
    *,
    min_previous_keys=AUTO_SYNC_MIN_PREVIOUS_KEYS,
    min_retained_keys=AUTO_SYNC_MIN_RETAINED_KEYS,
    min_retained_ratio=AUTO_SYNC_MIN_RETAINED_RATIO,
):
    """Reject an implausibly small automatic subscription snapshot."""
    previous_count = len(key_pool_store.dedupe_key_list(previous_managed_keys or []))
    fetched_count = len(key_pool_store.dedupe_key_list(fetched_keys or []))
    if previous_count <= 0:
        return False
    if previous_count < max(1, int(min_previous_keys or 1)):
        return fetched_count < previous_count
    retained_floor = max(
        max(1, int(min_retained_keys or 1)),
        int(previous_count * max(0.0, float(min_retained_ratio or 0.0))),
    )
    return fetched_count < retained_floor


def validate_subscription_snapshot(proto, fetched_keys, previous_managed_keys=None):
    """Return selected keys only when a subscription snapshot is safe to apply."""
    selected_keys = subscription_keys_for_protocol(proto, fetched_keys)
    if not selected_keys:
        raise SubscriptionSnapshotError('subscription did not return keys for the selected protocol')
    if subscription_sync_shrink_is_suspicious(previous_managed_keys, selected_keys):
        raise SuspiciousSubscriptionShrink(
            'subscription returned a suspiciously small key set; pool replacement blocked'
        )
    return selected_keys


def subscription_refresh_is_due(record, now, *, interval_seconds, retry_seconds):
    """Use the retry delay after a failed attempt that followed an older success."""
    record = record if isinstance(record, dict) else {}
    try:
        now = float(now)
        last_success = float(record.get('last_success_at') or 0)
        last_attempt = float(record.get('last_attempt_at') or 0)
        interval_seconds = max(0.0, float(interval_seconds or 0))
        retry_seconds = max(0.0, float(retry_seconds or 0))
    except (TypeError, ValueError):
        return False
    if last_attempt > last_success:
        return now - last_attempt >= retry_seconds
    if last_success:
        return now - last_success >= interval_seconds
    if last_attempt:
        return now - last_attempt >= retry_seconds
    return True


def subscription_source_protocol(proto):
    proto = str(proto or '').strip()
    return PROTOCOL_SUBSCRIPTION_SOURCE.get(proto, proto)


def subscription_keys_for_protocol(proto, fetched_keys):
    source_proto = subscription_source_protocol(proto)
    if not isinstance(fetched_keys, dict):
        return []
    return key_pool_store.dedupe_key_list(fetched_keys.get(source_proto, []) or [])


def sync_subscription_keys_to_pool(pools, proto, fetched_keys, previous_managed_keys=None, preserve_keys=None, shared_keys=None):
    pools, _removed_placeholders = key_pool_store.remove_subscription_error_placeholders_from_pools(pools)
    if proto not in pools:
        pools[proto] = []
    managed_keys = subscription_keys_for_protocol(proto, fetched_keys)
    managed_set = set(managed_keys)
    previous_set = set(key_pool_store.dedupe_key_list(previous_managed_keys or []))
    preserve_set = set(key_pool_store.dedupe_key_list(list(preserve_keys or []) + list(shared_keys or [])))
    retained_keys = [
        key_value
        for key_value in key_pool_store.dedupe_key_list(preserve_keys or [])
        if key_value in previous_set and key_value not in managed_set
    ]
    current_keys = key_pool_store.dedupe_key_list(pools.get(proto, []) or [])
    removed_keys = [
        key_value
        for key_value in current_keys
        if key_value in previous_set and key_value not in managed_set and key_value not in preserve_set
    ]
    kept_keys = [
        key_value
        for key_value in current_keys
        if key_value not in previous_set or key_value in managed_set or key_value in preserve_set
    ]
    existing = set(kept_keys)
    added_keys = []
    for key_value in managed_keys:
        if key_value in existing:
            continue
        kept_keys.append(key_value)
        existing.add(key_value)
        added_keys.append(key_value)
    pools[proto] = kept_keys
    state_managed_keys = key_pool_store.dedupe_key_list(list(managed_keys) + retained_keys)
    return pools, added_keys, removed_keys, state_managed_keys


def _normalize_subscription_record(item, index=1):
    item = item if isinstance(item, dict) else {}
    url = str(item.get('url') or '').strip()
    raw = item.get('managed_keys') or []
    managed = key_pool_store.remove_subscription_error_placeholders(raw)[0]
    imported = item.get('imported_keys', raw) or []
    return {
        'id': hashlib.sha256(url.encode('utf-8')).hexdigest()[:20] if url else '',
        'name': ' '.join(str(item.get('name') or f'Подписка {index}').split())[:80],
        'url': url,
        'hwid_enabled': bool(item.get('hwid_enabled')),
        **({'pending_probe_ids': [key for key in item['pending_probe_ids']
                                  if isinstance(key, str) and re.fullmatch('[0-9a-f]{40}', key)]}
           if isinstance(item.get('pending_probe_ids'), list) and item['pending_probe_ids'] else {}),
        'last_attempt_at': float(item.get('last_attempt_at') or 0),
        'last_success_at': float(item.get('last_success_at') or 0),
        'last_error': str(item.get('last_error') or '').strip(),
        'managed_keys': managed,
        'imported_keys': (list(managed) if imported == raw else
                          key_pool_store.remove_subscription_error_placeholders(imported)[0]),
    }


def normalize_subscription_state(payload):
    """Read legacy single records and preserve independently managed sources.

    The first-record fields remain available to older readers; sources is the
    authoritative list for this version, including an explicitly empty list.
    """
    if not isinstance(payload, dict):
        payload = {}
    entries = payload.get('subscriptions') if isinstance(payload.get('subscriptions'), dict) else payload
    state = {}
    for proto in key_pool_store.PROTOCOLS:
        item = entries.get(proto, {}) if isinstance(entries, dict) else {}
        if not isinstance(item, dict):
            item = {}
        raw_sources = item.get('sources')
        if not isinstance(raw_sources, list):
            raw_sources = [item] if item.get('url') or item.get('managed_keys') else []
        sources = {}
        for raw in raw_sources:
            if not isinstance(raw, dict):
                continue
            record = _normalize_subscription_record(raw, len(sources) + 1)
            if record['url'] or record['managed_keys']:
                sources[record['url']] = record
        records = list(sources.values())
        state[proto] = dict(records[0] if records else _normalize_subscription_record({}))
        state[proto]['sources'] = records
    return state


def iter_subscription_records(state, *, normalized=False):
    if not normalized or not all(isinstance(item, dict) and 'sources' in item for item in state.values()):
        state = normalize_subscription_state(state)
    for proto, item in state.items():
        for record in item['sources']:
            if record['url']:
                yield proto, record


def subscription_record_for_url(state, proto, url, *, normalized=False):
    url = str(url or '').strip()
    return next((record for owner, record in iter_subscription_records(state, normalized=normalized)
                 if owner == proto and record['url'] == url), {})


def update_subscription_record(state, proto, **updates):
    state = normalize_subscription_state(state)
    if proto not in state:
        raise ValueError('Неизвестный протокол')
    url = str(updates.get('url') or '').strip()
    if not url:
        raise ValueError('Укажите адрес подписки')
    records = state[proto]['sources']
    record = next((item for item in records if item['url'] == url), None)
    if record is None:
        names = {item['name'] for item in records}
        index = 1
        while f'Подписка {index}' in names:
            index += 1
        record = _normalize_subscription_record({'url': url}, index)
        records.append(record)
    updates = dict(updates)
    if not str(updates.get('name') or '').strip():
        updates.pop('name', None)
    record.update(updates)
    # Other sources have already been validated. Rebuild the legacy mirror.
    index = records.index(record)
    records[index] = _normalize_subscription_record(record, index + 1)
    state[proto] = dict(records[0], sources=records)
    return state


def other_subscription_keys(state, proto, url, *, normalized=False):
    return key_pool_store.dedupe_key_list([
        key for owner, record in iter_subscription_records(state, normalized=normalized)
        if owner == proto and record['url'] != str(url or '').strip()
        for key in record['managed_keys'] + record['imported_keys']
    ])


def remove_subscription_record(state, proto, subscription_id):
    state = normalize_subscription_state(state)
    records = state.get(proto, {}).get('sources', [])
    retained = [record for record in records if record['id'] != subscription_id]
    if not subscription_id or len(retained) == len(records):
        raise ValueError('Подписка не найдена. Обновите страницу.')
    state[proto]['sources'] = retained
    return normalize_subscription_state(state)


def serialize_subscription_state(state, *, normalized=False):
    if not normalized:
        state = normalize_subscription_state(state)
    return {'schema': 2, 'subscriptions': state}


def nightly_pool_probe_window_date(timestamp, *, start_hour=3, end_hour=6, localtime=time.localtime):
    """Return the local calendar day for a configured nightly window, or ``''``.

    The caller persists the returned day after dispatching the full probe, which
    prevents duplicate launches when the maintenance scheduler wakes every few
    minutes or the bot restarts during the same window.
    """
    try:
        start_hour = max(0, min(23, int(start_hour)))
        end_hour = max(start_hour + 1, min(24, int(end_hour)))
        local = localtime(float(timestamp))
    except Exception:
        return ''
    if not start_hour <= int(local.tm_hour) < end_hour:
        return ''
    return time.strftime('%Y-%m-%d', local)


def nightly_pool_probe_due_date(timestamp, *, start_hour=3, end_hour=6, localtime=time.localtime):
    """Return the local day whose nightly probe is already due.

    Unlike :func:`nightly_pool_probe_window_date`, this remains valid after the
    nominal window closes.  A scheduler can therefore persist a pending run and
    safely retry it after a busy router, a subscription failure, or a restart.
    """
    try:
        start_hour = max(0, min(23, int(start_hour)))
        end_hour = max(start_hour + 1, min(24, int(end_hour)))
        local = localtime(float(timestamp))
    except Exception:
        return ''
    if int(local.tm_hour) < start_hour:
        return ''
    return time.strftime('%Y-%m-%d', local)


def latest_recent_subscription_success_at(state, now, *, max_age_seconds):
    """Return the newest eligible subscription refresh in a bounded age window."""
    try:
        now = float(now)
        max_age_seconds = max(0.0, float(max_age_seconds))
    except (TypeError, ValueError):
        return 0.0
    latest = 0.0
    for _proto, record in iter_subscription_records(state):
        if not record.get('url') or not record.get('hwid_enabled'):
            continue
        try:
            success_at = float(record.get('last_success_at') or 0.0)
        except (TypeError, ValueError):
            continue
        if success_at <= 0.0 or success_at > now or now - success_at > max_age_seconds:
            continue
        latest = max(latest, success_at)
    return latest


def subscription_public_settings(state):
    state = normalize_subscription_state(state)
    return {
        proto: {
            'hwid_enabled': any(record['hwid_enabled'] for record in item['sources']),
            'last_success_at': max((record['last_success_at'] for record in item['sources']), default=0),
            'last_error': 'Ошибка обновления' if any(record['last_error'] for record in item['sources']) else '',
            'sources': [{
                'id': record['id'],
                'name': record['name'],
                'hwid_enabled': record['hwid_enabled'],
                'key_count': len(record['imported_keys']),
                'last_success_at': record['last_success_at'],
                'last_error': 'Не удалось обновить подписку' if record['last_error'] else '',
            } for record in item['sources'] if record['url']],
        }
        for proto, item in state.items()
    }


def apply_hwid_to_subscription_request(
    url,
    hwid,
    *,
    query_param='hwid',
    header_names=DEFAULT_HWID_HEADER_NAMES,
):
    hwid = normalize_subscription_hwid(hwid)
    if not hwid:
        return str(url or ''), {}
    request_url = str(url or '').strip()
    parsed = urlparse(request_url)
    query_param = str(query_param or '').strip()
    if query_param:
        query = [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if key != query_param
        ]
        query.append((query_param, hwid))
        request_url = parsed._replace(query=urlencode(query)).geturl()
    headers = {
        str(name).strip(): hwid
        for name in (header_names or ())
        if str(name or '').strip()
    }
    return request_url, headers


_HWID_PATTERNS = (
    re.compile(r'\bhw[_\-\s]?id\b\s*[:=]\s*([A-Za-z0-9_.:-]{4,128})', re.I),
    re.compile(r'\b(?:hwid|hardware\s+id|device\s+id|serial(?:\s+number)?)\b\s*[:=]\s*([A-Za-z0-9_.:-]{4,128})', re.I),
    re.compile(r'\b(?:service\s+tag|serial)\b\s*[:=]\s*([A-Za-z0-9_.:-]{4,128})', re.I),
    re.compile(r'\b(?:серийн(?:ый|ого)?\s+номер|идентификатор)\b\s*[:=]\s*([A-Za-z0-9_.:-]{4,128})', re.I),
)


def extract_router_hwid(text):
    text = str(text or '')
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        for pattern in _HWID_PATTERNS:
            match = pattern.search(line)
            if match:
                return match.group(1).strip()
    return ''
