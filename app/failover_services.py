"""Route-scoped admission policy shared by Telegram and YouTube failover."""
import hashlib
import json
import time
import threading
from pathlib import Path
from urllib.parse import urlsplit

from protocol_catalog import PROTOCOL_ROUTE_NAMES
from transparent_route_policy import compile_route_entries

FAILURE_TTL = 300
MAX_CANDIDATES = 8
_active_probe_lock = threading.Lock()
_active_probe_started = None
_last_isolated_probe = None


def claim_stalled_probe_fallback(clock=time.monotonic):
    """Allow a single bounded child occasionally if DNS outlives the thread."""
    global _last_isolated_probe
    now = clock()
    started = _active_probe_started
    if (started is None or now - started < 90 or not _active_probe_lock.locked()
            or (_last_isolated_probe is not None and now - _last_isolated_probe < 300)):
        return False
    _last_isolated_probe = now
    return True


class ScreenedCandidate:
    """One successful full Telegram screen, local to one serialized attempt."""
    def __init__(self, proto, key, revision, original, deadline, authenticated, ticket=None):
        self.ticket = ticket
        self.identity = (proto, key, revision, authenticated)
        self.original = original
        self.pool_digest = self.contract_inputs = None
        now = time.monotonic()
        self.expires = now + 8
        self.stop = deadline - 20

    def member(self, path):
        # Re-read under the pool lock. Never authorize from a recovery file
        # or a timestamp if the active pool is missing or malformed.
        from key_pool_store import normalize_key_pools
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).digest()
        if digest != self.pool_digest:
            value = json.loads(raw.decode('utf-8'))
            proto, key = self.identity[:2]
            if not isinstance(value, dict) or key not in normalize_key_pools(value).get(proto, ()):
                return False
            self.pool_digest = digest
        return True

    def remaining(self):
        return self.stop - time.monotonic()

    def matches(self, proto, key, contract, authenticated):
        return (self.remaining() > 0 and contract.get('telegram') is True and
                self.identity == (proto, key, contract.get('revision'), authenticated))

    def consume(self):
        expires, self.expires = self.expires, 0
        return time.monotonic() < expires and self.remaining() > 0


def service_label(service):
    return {'chatgpt_services': 'ChatGPT / Codex', 'discord': 'Discord',
            'meta': 'Instagram / Facebook', 'telegram': 'Telegram', 'youtube': 'YouTube',
            'budget': 'лимит времени'}.get(service, service)


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def check_signature(check):
    return signature({'id': check['id'], 'urls': check.get('urls') or [check.get('url', '')]})


def target_owners(target, policies):
    host = (urlsplit(target).hostname or '').lower().rstrip('.')
    owners = set()
    for proto, policy in policies.items():
        for token in policy['domains']:
            kind, domain = token.split(':', 1)
            if host == domain or (kind == 'domain' and host.endswith('.' + domain)):
                owners.add(proto)
                break
        try:
            import ipaddress
            address = ipaddress.ip_address(host)
            if any(address in ipaddress.ip_network(net) for net in policy['ips']):
                owners.add(proto)
        except ValueError:
            pass
    return owners


def build_contracts(checks, routes, *, telegram_proto='', youtube_proto=''):
    """Protect only enabled checks belonging to a route, never shared CDN IPs.

    Split checks retain only their route's endpoints. Ambiguous domain owners
    protect both possible routes instead of guessing which inbound wins.
    """
    from probe_cache import custom_checks_signature
    policies = {p: compile_route_entries(entries) for p, entries in routes.items()}
    result = {p: {'custom': [], 'telegram': p == telegram_proto,
                  'youtube': p == youtube_proto} for p in PROTOCOL_ROUTE_NAMES}
    # Only reuse within this exact policy snapshot. Preserve order, duplicate
    # URLs and all owners of shared targets.
    owners = {}
    for check in checks:
        targets = check.get('urls') or [check.get('url', '')]
        for url in targets:
            if url not in owners:
                owners[url] = target_owners(url, policies)
        for proto in result:
            selected = [url for url in targets if proto in owners[url]]
            if selected:
                item = dict(check, url=selected[0], urls=selected)
                result[proto]['custom'].append(item)
    revision = signature({'checks': checks, 'routes': {p: sorted(v) for p, v in routes.items()},
                          'telegram': telegram_proto, 'youtube': youtube_proto})
    legacy_signature = custom_checks_signature(checks)
    legacy_checks = {c['id']: check_signature(c) for c in checks}
    for contract in result.values():
        contract['revision'] = revision
        contract['legacy_signature'] = legacy_signature
        contract['legacy_checks'] = legacy_checks.copy()
    return result


def required_route_recovery(state, identity, *, check_active, select_candidate,
                            still_valid, apply_candidate, now, cooldown=300):
    """Bounded independent recovery; unknown evidence never triggers a switch.

    The injected apply operation must verify and persist atomically or roll back.
    A changed key/route invalidates failures, but never the route cooldown.
    """
    if state.get('identity') != identity:
        hold = state.get('cooldown_until', 0)
        state.clear()
        state.update(identity=identity, failures=0, retry_at=hold, cooldown_until=hold)
    if now < state.get('retry_at', 0):
        return False
    state['retry_at'] = now + 60
    evidence = check_active()
    verdict = evidence.get('verdict') if isinstance(evidence, dict) else evidence
    service = evidence.get('service', '') if isinstance(evidence, dict) else 'route'
    if verdict is True:
        state['last_ok'] = now
    if verdict is False:
        state['last_fail'] = now
    if verdict is not False:
        state['failures'] = 0
        state['failure_service'] = ''
        state.pop('media_hold', None)
        return False
    if (state.get('failure_service') != service
            or now - state.get('first_failure_at', now) > 300):
        state.update(failures=0, first_failure_at=now, failure_service=service)
    state['failures'] += 1
    if state['failures'] < 3:
        return False
    candidate = select_candidate()
    if not candidate or not still_valid(candidate):
        return False
    state['retry_at'] = state['cooldown_until'] = now + cooldown
    apply_candidate(candidate)
    state['failures'] = 0
    return True


class RouteRecoveryGate:
    """One bounded, process-local recovery budget shared by all watchdogs.

    The host serializes apply operations. Reserve only after taking its lock;
    completion extends the hold from actual commit, regardless of key identity.
    """
    def __init__(self, cooldown=300):
        self.cooldown = max(300, cooldown)
        self._routes = {}
        self._reserved = {}
        self._rejected = {}
        self._lock = threading.RLock()

    def deferred(self, proto, now, *, reserve=False):
        with self._lock:
            if now < self._routes.get(proto, 0) or now < self._reserved.get(proto, (0,))[0]:
                return True
            if reserve:
                self._reserved[proto] = (now + self.cooldown, threading.get_ident())
            return False

    def release(self, proto, now):
        """Release only this worker's reservation, never another route's commit."""
        with self._lock:
            entry = self._reserved.get(proto)
            if entry and entry[1] == threading.get_ident():
                self._reserved.pop(proto)
                self._routes[proto] = max(self._routes.get(proto, 0), now + 30)

    def committed(self, proto, now):
        with self._lock:
            self._reserved.pop(proto, None)
            self._routes[proto] = now + self.cooldown

    def reject(self, proto, key_id, now):
        with self._lock:
            self._rejected = {k: until for k, until in self._rejected.items() if until > now}
            if len(self._rejected) >= 48:
                self._rejected.pop(next(iter(self._rejected)))
            self._rejected[(proto, key_id)] = now + 2 * self.cooldown

    def eligible(self, proto, key_id, now):
        with self._lock:
            return now >= self._rejected.get((proto, key_id), 0)


def load_contracts(checks, *, telegram_proto='', youtube_proto='', unblock_dir='/opt/etc/unblock', memo=None):
    routes = {}
    for proto, route in PROTOCOL_ROUTE_NAMES.items():
        path = Path(unblock_dir, route + '.txt')
        try:
            routes[proto] = path.read_text(encoding='utf-8').splitlines()
        except FileNotFoundError:
            routes[proto] = []
    if memo is not None:
        from copy import deepcopy
        inputs = (signature(checks), routes, telegram_proto, youtube_proto)
        if memo.contract_inputs == inputs:
            return deepcopy(memo.contracts)
    result = build_contracts(checks, routes, telegram_proto=telegram_proto, youtube_proto=youtube_proto)
    if memo is not None:
        memo.contracts, memo.contract_inputs = deepcopy(result), inputs
    return result


def candidate_priority(entry, contract, now):
    """Rank only fresh evidence for services actually assigned to this route."""
    from probe_cache import service_checked_at

    def fresh(stamp):
        try:
            return 0 <= now - float(stamp or 0) < 3600 and float(stamp or 0) > 0
        except (ValueError, TypeError):
            return False

    results = []
    for name, field in (('telegram', 'tg'), ('youtube', 'yt')):
        if contract.get(name):
            stamp = service_checked_at(entry, field)
            results.append(entry.get(field + '_ok') if fresh(stamp) else None)
    for check in contract.get('custom', []):
        cid = check['id']
        stamp = (entry.get('custom_times') or {}).get(cid)
        sig = (entry.get('custom_signatures') or {}).get(cid)
        if not sig and entry.get('custom_sig') == contract.get('legacy_signature'):
            sig = (contract.get('legacy_checks') or {}).get(cid)
            stamp = entry.get('custom_ts')
        results.append((entry.get('custom') or {}).get(cid)
                       if sig == check_signature(check) and fresh(stamp) else None)
    if any(v is False for v in results):
        return 2
    return 0 if results and all(v is True for v in results) else 1


def recent_failure(entry, contract, *, now=None):
    now = time.time() if now is None else now
    for check in contract.get('custom', []):
        check_id = check['id']
        stamp = (entry.get('custom_times') or {}).get(check_id, 0)
        sig = (entry.get('custom_signatures') or {}).get(check_id)
        if not sig and entry.get('custom_sig') == contract.get('legacy_signature'):
            sig = (contract.get('legacy_checks') or {}).get(check_id)
            stamp = entry.get('custom_ts', 0)
        if (entry.get('custom') or {}).get(check_id) is False and sig == check_signature(check):
            try:
                stamp = float(stamp or 0)
            except (TypeError, ValueError):
                stamp = 0
            if stamp > 0 and 0 <= now - stamp < FAILURE_TTL:
                return check_id
    return ''


def check_required(proxy_url, contract, *, primary, check_telegram, check_http,
                   check_custom, timeouts=(2, 3), deadline=None, clock=time.monotonic):
    """Return tri-state verdict and results; unknown is never saved as a failure."""
    from proxy_status import is_transient_status_text
    from youtube_healthcheck import check_youtube_through_proxy
    values = {'custom': {}}
    def budget():
        return deadline is None or clock() < deadline
    def limits():
        remaining = max(0.2, deadline - clock()) if deadline is not None else sum(timeouts)
        return min(timeouts[0], remaining / 2), min(timeouts[1], remaining / 2)
    for service in ('telegram', 'youtube'):
        if service == primary or not contract.get(service):
            continue
        if not budget():
            return None, 'budget', values
        connect, read = limits()
        if service == 'telegram':
            ok, _ = check_telegram(proxy_url, connect_timeout=connect, read_timeout=read)
            values['tg_ok'] = ok
        else:
            ok, _ = check_youtube_through_proxy(check_http, proxy_url,
                http_timeouts=(connect, read), profile='pulse', retry_unstable=False)
            values['yt_ok'] = ok
        if ok is not True:
            return ok, service, values
    for check in contract.get('custom', []):
        verdict = False
        for url in check.get('urls') or [check['url']]:
            for attempt in range(2):
                if not budget():
                    return None, 'budget', values
                connect, read = limits()
                ok, message = check_custom(proxy_url, url, connect_timeout=connect, read_timeout=read)
                if ok is None:
                    return None, check['id'], values
                if ok or attempt or not is_transient_status_text(message):
                    break
            if ok:
                verdict = True
                break
        values['custom'][check['id']] = verdict
        if not verdict:
            return False, check['id'], values
    return True, '', values


def probe_active_route(proxy_url, contract, *, authenticated, check_http,
                       check_custom, timeouts, timeout):
    """Share the bot's imported transports for the periodic, read-only check.

    A stalled resolver must neither block the scheduler nor accumulate threads.
    Only the waiting caller can publish evidence or initiate recovery.
    """
    from health_check_runner import _check_telegram

    if not proxy_url or timeout <= 0 or not _active_probe_lock.acquire(blocking=False):
        return None
    global _active_probe_started
    _active_probe_started = time.monotonic()
    deadline = _active_probe_started + timeout
    completed = []

    def telegram(url, **limits):
        return _check_telegram(dict(limits, authenticated=authenticated, proxy_url=url))

    def probe():
        try:
            completed.append(check_required(
                proxy_url, contract, primary='', check_telegram=telegram,
                check_http=check_http, check_custom=check_custom,
                timeouts=timeouts, deadline=deadline))
        except Exception:
            # Treat transport errors without a verdict as missing evidence.
            pass
        finally:
            _active_probe_lock.release()

    try:
        worker = threading.Thread(target=probe, name='active-route-check', daemon=True)
        worker.start()
    except Exception:
        _active_probe_lock.release()
        raise
    worker.join(max(0.0, deadline - time.monotonic()))
    if worker.is_alive() or not completed or time.monotonic() >= deadline:
        return None
    return completed[0]


def record_required(record, proto, key, contract, values, *, kind='screening'):
    kwargs = {k: v for k, v in values.items() if k != 'custom' and v is not None}
    custom = values.get('custom') or {}
    if custom:
        kwargs.update(custom=custom, custom_checks=[c for c in contract.get('custom', []) if c['id'] in custom])
    if kwargs:
        record(proto, key, verification_kind=kind, allow_recent_success_downgrade=True, **kwargs)
