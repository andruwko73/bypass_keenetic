import base64
import json
import os
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from threading import local
import time
from urllib.parse import unquote, urlsplit

from protocol_catalog import (
    PROTOCOL_DISPLAY_ORDER,
    SUPPORTED_KEY_SCHEMES,
    protocol_for_scheme,
)


PROTOCOLS = PROTOCOL_DISPLAY_ORDER
RECOVERY_SUFFIX = '.last-good'


class KeyPoolLoadError(OSError):
    """Raised when an existing pool file cannot be read safely."""
SUBSCRIPTION_ERROR_LABELS = frozenset((
    'app not supported',
    'application not supported',
    'enable hwid',
    'hwid required',
    'incompatible app',
))


def _normalized_subscription_label(value):
    return ' '.join(unquote(str(value or '')).split()).casefold()


def _subscription_key_label(key_value):
    key_value = str(key_value or '').strip()
    parsed = urlsplit(key_value)
    if parsed.scheme.casefold() != 'vmess':
        return parsed.fragment
    try:
        payload = key_value.split('://', 1)[1].split('#', 1)[0]
        decoded = base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)).decode('utf-8')
        item = json.loads(decoded)
        return item.get('ps', '') if isinstance(item, dict) else ''
    except Exception:
        return parsed.fragment


def subscription_key_is_error_placeholder(key_value):
    """Recognize provider error sentinels disguised as supported proxy keys."""
    return _normalized_subscription_label(_subscription_key_label(key_value)) in SUBSCRIPTION_ERROR_LABELS


def dedupe_key_list(keys):
    result = []
    seen = set()
    for key_value in keys or []:
        key_value = str(key_value or '').strip()
        if not key_value or key_value in seen:
            continue
        seen.add(key_value)
        result.append(key_value)
    return result


_subscription_scan = local()


@contextmanager
def subscription_label_cache():
    """Reuse pure label checks for one import on this thread only."""
    if hasattr(_subscription_scan, 'check'):
        yield
        return
    check = lru_cache(maxsize=512)(subscription_key_is_error_placeholder)
    _subscription_scan.check = check
    try:
        yield
    finally:
        del _subscription_scan.check
        check.cache_clear()


def remove_subscription_error_placeholders(keys):
    normalized = dedupe_key_list(keys)
    check = getattr(_subscription_scan, 'check', subscription_key_is_error_placeholder)
    cleaned = [key_value for key_value in normalized if not check(key_value)]
    return cleaned, len(normalized) - len(cleaned)


def normalize_key_pools(pools):
    return {
        proto: dedupe_key_list((pools or {}).get(proto, []))
        for proto in PROTOCOLS
    }


def remove_subscription_error_placeholders_from_pools(pools):
    pools = normalize_key_pools(pools)
    removed = 0
    for proto in PROTOCOLS:
        pools[proto], protocol_removed = remove_subscription_error_placeholders(pools.get(proto, []))
        removed += protocol_removed
    return pools, removed


def key_protocol_for_pool(default_proto, key_value):
    default_proto = str(default_proto or '').strip()
    key_value = str(key_value or '').strip()
    try:
        scheme = (urlsplit(key_value).scheme or '').strip().lower()
    except Exception:
        scheme = ''
    return protocol_for_scheme(scheme, default_proto)


def key_has_supported_scheme(key_value):
    try:
        scheme = (urlsplit(str(key_value or '').strip()).scheme or '').strip().lower()
    except Exception:
        scheme = ''
    return scheme in SUPPORTED_KEY_SCHEMES


def repair_key_pool_protocols(pools):
    pools = normalize_key_pools(pools)
    repaired = {proto: [] for proto in PROTOCOLS}
    seen = {proto: set() for proto in PROTOCOLS}
    moved = {proto: {target: 0 for target in PROTOCOLS} for proto in PROTOCOLS}
    for proto in PROTOCOLS:
        for key_value in pools.get(proto, []) or []:
            key_value = str(key_value or '').strip()
            if not key_value:
                continue
            target = key_protocol_for_pool(proto, key_value)
            if target not in repaired:
                target = proto
            if key_value in seen[target]:
                continue
            repaired[target].append(key_value)
            seen[target].add(key_value)
            if target != proto:
                moved[proto][target] += 1
    moved = {
        proto: {target: count for target, count in targets.items() if count}
        for proto, targets in moved.items()
        if any(targets.values())
    }
    return repaired, moved


def _read_key_pools_file(path):
    with open(path, 'r', encoding='utf-8') as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError('key pool root must be an object')
    return normalize_key_pools(value)


def load_key_pools(path):
    recovery_path = f'{path}{RECOVERY_SUFFIX}'
    primary_error = None
    try:
        return _read_key_pools_file(path)
    except FileNotFoundError as error:
        primary_error = error
        if not os.path.exists(recovery_path):
            return {proto: [] for proto in PROTOCOLS}
    except (OSError, ValueError, TypeError) as error:
        primary_error = error
    try:
        return _read_key_pools_file(recovery_path)
    except (OSError, ValueError, TypeError) as recovery_error:
        raise KeyPoolLoadError(f'cannot read key pools or recovery: {path}') from (primary_error or recovery_error)


def _atomic_write_key_pools(path, pools):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix='.key_pools_', suffix='.json', dir=directory or None)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            json.dump(pools, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def save_key_pools(path, pools, *, skip_identical=False):
    pools, _ = repair_key_pool_protocols(pools)
    if skip_identical:
        # Check both exact payloads, including a missing or damaged backup.
        try:
            for current in (path, f'{path}{RECOVERY_SUFFIX}'):
                with open(current, 'r', encoding='utf-8') as stream:
                    if json.load(stream) != pools:
                        break
            else:
                return pools
        except (OSError, ValueError, TypeError):
            pass
    _atomic_write_key_pools(f'{path}{RECOVERY_SUFFIX}', pools)
    _atomic_write_key_pools(path, pools)
    return pools


def ensure_current_keys_in_pools(pools, current_keys):
    pools = normalize_key_pools(pools)
    changed = False
    for proto in PROTOCOLS:
        key_value = str((current_keys or {}).get(proto) or '').strip()
        keys = dedupe_key_list(pools.get(proto, []) or [])
        original_keys = list(keys)
        if key_value and key_value not in keys:
            keys.append(key_value)
        pools[proto] = keys
        if keys != original_keys:
            changed = True
    return pools, changed


def set_active_key(pools, proto, key):
    pools = normalize_key_pools(pools)
    key = str(key or '').strip()
    if proto not in pools or not key:
        return pools
    keys = dedupe_key_list(pools.get(proto, []) or [])
    if key not in keys:
        keys.append(key)
    pools[proto] = keys
    return pools


def add_keys_to_pool(pools, proto, keys_text):
    pools = normalize_key_pools(pools)
    if proto not in pools:
        pools[proto] = []
    new_keys = [line.strip() for line in (keys_text or '').splitlines() if line.strip()]
    added_keys = []
    existing = set(pools.get(proto, []) or [])
    for key_value in new_keys:
        if key_value in existing:
            continue
        pools[proto].append(key_value)
        existing.add(key_value)
        added_keys.append(key_value)
    return pools, added_keys


def add_keys_to_pools_by_protocol(pools, proto, keys_text):
    pools = normalize_key_pools(pools)
    proto = str(proto or '').strip()
    if proto not in pools:
        pools[proto] = []
    added_by_proto = {item: [] for item in PROTOCOLS}
    existing = {item: set(pools.get(item, []) or []) for item in PROTOCOLS}
    new_keys = [line.strip() for line in (keys_text or '').splitlines() if line.strip()]
    for key_value in new_keys:
        if not key_has_supported_scheme(key_value):
            continue
        target = key_protocol_for_pool(proto, key_value)
        if target not in pools:
            target = proto
        if key_value in existing[target]:
            continue
        pools[target].append(key_value)
        existing[target].add(key_value)
        added_by_proto[target].append(key_value)
    pools, _ = repair_key_pool_protocols(pools)
    added_by_proto = {
        item: values
        for item, values in added_by_proto.items()
        if values
    }
    return pools, added_by_proto


def classify_subscription_keys(raw_text):
    try:
        decoded = base64.b64decode(raw_text + '=' * (-len(raw_text) % 4)).decode('utf-8')
    except Exception:
        decoded = raw_text
    result = {proto: [] for proto in PROTOCOLS}
    for key_value in decoded.splitlines():
        key_value = key_value.strip()
        if not key_value:
            continue
        scheme = urlsplit(key_value).scheme.casefold()
        proto = protocol_for_scheme(scheme)
        if not proto:
            continue
        if subscription_key_is_error_placeholder(key_value):
            raise ValueError('subscription returned an unsupported application placeholder')
        result[proto].append(key_value)
    return result


def add_subscription_keys_to_pool(pools, proto, fetched_keys):
    pools = normalize_key_pools(pools)
    if proto not in pools:
        pools[proto] = []
    source_proto = 'vless' if proto == 'vless2' else proto
    added_keys = []
    existing = set(pools.get(proto, []) or [])
    for key_value in (fetched_keys or {}).get(source_proto, []) or []:
        if key_value in existing:
            continue
        pools[proto].append(key_value)
        existing.add(key_value)
        added_keys.append(key_value)
    return pools, added_keys


def delete_pool_key(pools, proto, key_value):
    pools = normalize_key_pools(pools)
    if proto not in pools:
        return pools, False
    key_value = str(key_value or '').strip()
    keys = dedupe_key_list(pools.get(proto, []) or [])
    if key_value not in keys:
        pools[proto] = keys
        return pools, False
    pools[proto] = [candidate for candidate in keys if candidate != key_value]
    return pools, True


def clear_pool(pools, proto):
    pools = normalize_key_pools(pools)
    if proto not in pools:
        return pools, []
    removed_keys = dedupe_key_list(pools.get(proto, []) or [])
    pools[proto] = []
    return pools, removed_keys


def failover_candidates(
    pools,
    current_proto,
    current_key,
    protocols=PROTOCOLS,
    key_probe_cache=None,
    hash_key=None,
    service='telegram',
    exclude_keys=None,
    recent_failure_backoff_seconds=0,
    skip_failed=False,
    now=None,
    retry_expired=False,
):
    from probe_cache import service_checked_at
    pools = normalize_key_pools(pools)
    current_proto = str(current_proto or '').strip()
    current_key = str(current_key or '').strip()
    exclude_keys = {str(key or '').strip() for key in (exclude_keys or ()) if str(key or '').strip()}
    key_probe_cache = key_probe_cache or {}
    service_field = 'yt_ok' if service == 'youtube' else 'tg_ok'
    try:
        now_ts = int(time.time() if now is None else now)
    except Exception:
        now_ts = 0
    try:
        failure_backoff = max(0, int(recent_failure_backoff_seconds or 0))
    except Exception:
        failure_backoff = 0

    def probe_score(key_value):
        if service == 'route':
            # Telegram cache must neither filter nor rank an unrelated route.
            return (2, 0, False)
        probe = {}
        if not key_probe_cache or not hash_key:
            pass
        else:
            probe = key_probe_cache.get(hash_key(key_value), {})
            if not isinstance(probe, dict):
                probe = {}
        try:
            checked_ts = int(service_checked_at(probe, service_field[:2]) or 0)
        except Exception:
            checked_ts = 0
        if service == 'youtube':
            try:
                score = int(probe.get('yt_score'))
            except Exception:
                score = None
            if score is None:
                if probe.get(service_field) is True:
                    score = 60
                elif service_field in probe and probe.get(service_field) is False:
                    score = 0
                else:
                    score = 30
            stability = str(probe.get('yt_stability') or '').strip().lower()
            if stability == 'unstable':
                score = min(score, 65)
            elif stability == 'fail':
                score = 0
            try:
                error_rate = float(probe.get('yt_error_rate') or 0)
            except Exception:
                error_rate = 0.0
            if error_rate > 0 and stability == 'unstable':
                score = max(0, score - int(round(error_rate * 100)))
            elif error_rate > 0:
                score = max(0, score - min(10, int(round(error_rate * 40))))
        elif probe.get(service_field) is True:
            score = 3
        elif service_field in probe and probe.get(service_field) is False:
            score = 1
        else:
            score = 2
        recently_failed = bool(
            service != 'youtube' and
            probe.get(service_field) is False and
            failure_backoff > 0 and
            checked_ts > 0 and
            now_ts > 0 and
            0 <= now_ts - checked_ts < failure_backoff
        )
        return (score, checked_ts, recently_failed)

    protocol_order = [proto for proto in (protocols or PROTOCOLS) if proto in pools]
    priority = []
    if current_proto in protocol_order:
        priority.append(current_proto)
    if current_proto == 'vless' and 'vless2' in protocol_order:
        priority.append('vless2')
    elif current_proto == 'vless2' and 'vless' in protocol_order:
        priority.append('vless')
    for proto in protocol_order:
        if proto not in priority:
            priority.append(proto)
    candidates = []
    expired = []
    for proto_rank, proto in enumerate(priority):
        for index, key_value in enumerate(pools.get(proto, []) or []):
            key_value = str(key_value or '').strip()
            if not key_value:
                continue
            if proto == current_proto and key_value == current_key:
                continue
            if key_value in exclude_keys:
                continue
            score, checked_ts, recently_failed = probe_score(key_value)
            if recently_failed:
                continue
            if service != 'youtube' and skip_failed and score <= 1:
                if (retry_expired and proto == current_proto and checked_ts > 0
                        and now_ts - checked_ts >= max(300, failure_backoff)):
                    expired.append((proto, key_value, score, checked_ts, proto_rank, index))
                continue
            candidates.append((proto, key_value, score, checked_ts, proto_rank, index))
    # Only a confirmed outage can request these live rechecks. The normal
    # ranking and the worker limit still apply. Never install from cache.
    if not candidates:
        candidates = expired
    if service == 'youtube':
        candidates.sort(key=lambda item: (item[4], -item[2], -item[3], item[5]))
    else:
        candidates.sort(
            key=lambda item: (
                -item[2],
                item[3] if item[2] <= 1 else -item[3],
                item[4],
                item[5],
            )
        )
    candidates = [(proto, key_value) for proto, key_value, _score, _checked_ts, _proto_rank, _index in candidates]
    return candidates
