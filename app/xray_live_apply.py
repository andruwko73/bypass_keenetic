"""Restricted Xray API adapter for coordinated hot key changes.

Config/state must be attested by the caller;
data-plane validation, durable key storage and crash recovery are required.
No API exception is interpreted as permission to restart the shared core.
"""
from copy import deepcopy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile

from proxy_apply_coordinator import recovery_phase


API_TAG = 'bypass-api'
API_INBOUND = 'bypass-api-in'
DEFAULT_GUARD = 'bypass-default-guard'


class LiveApplyError(RuntimeError):
    """Errors deliberately exclude CLI output and configuration secrets."""


class PersistUncertain(LiveApplyError):
    """Disk commit point is unknown; do not guess which runtime to restore."""


class HysteriaCacheGuard:
    """26.2.6 caches HY2 clients by destination, ignoring new auth/TLS settings.

    Remember even failed trials for the lifetime of an attested core. Only
    hashes live in RAM; missing/corrupt history cannot authorize a hot switch.
    See upstream XTLS/Xray-core#5911. This guards, rather than fixes, that bug.
    """

    def __init__(self, path, limit=32):
        self.path, self.limit = Path(path), limit

    @staticmethod
    def _entry(outbound):
        if outbound.get('protocol') != 'hysteria':
            return None
        settings = outbound.get('settings') or {}
        address = str(settings.get('address', '')).lower()
        try:
            address = str(ipaddress.ip_address(address.strip('[]')))
        except ValueError:
            pass
        endpoint = [address, settings.get('port')]
        value = {key: item for key, item in outbound.items() if key != 'tag'}
        digest = lambda item: hashlib.sha256(json.dumps(item, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        return digest(endpoint), digest(value)

    def initialize(self, logical, identity):
        from proxy_apply_coordinator import _atomic_json
        entries = {}
        for outbound in logical['outbounds']:
            entry = self._entry(outbound)
            if entry:
                endpoint, spec = entry
                if endpoint in entries and entries[endpoint] != spec:
                    raise LiveApplyError('Conflicting Hysteria destinations in controlled config')
                entries[endpoint] = spec
        _atomic_json(self.path, {'schema': 1, 'identity': identity, 'entries': entries})

    def check(self, outbound, identity, *, reserve=False):
        entry = self._entry(outbound)
        if entry is None:
            return True
        from proxy_apply_state import _regular
        from proxy_apply_coordinator import _atomic_json
        try:
            raw, _ = _regular(self.path, 16384)
            value = json.loads(raw)
            entries = value['entries']
            if (value['schema'] != 1 or value['identity'] != identity or not isinstance(entries, dict) or
                    len(entries) > self.limit or any(len(k) != 64 or len(v) != 64 for k, v in entries.items())):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            raise LiveApplyError('Hysteria cache history requires a controlled load') from None
        endpoint, spec = entry
        if endpoint in entries:
            return entries[endpoint] == spec
        if len(entries) >= self.limit:
            raise LiveApplyError('Hysteria destination budget reached; controlled load required')
        if reserve:
            entries[endpoint] = spec
            _atomic_json(self.path, value)
        return True


def balancer_tag(logical_tag):
    return 'bypass-choice-' + logical_tag


def managed_config(config, *, api_port, targets=None):
    """Prepare fixed balancers; hot operations never reload the ruleset.

    Generation selectors are complete tags with a final delimiter. Xray's
    selector is a prefix match, so a plain 'proxy-vless' would also select V2.
    The permanent default guard prevents missing handlers falling through to
    a different proxy or direct. The final rule implements the original default.
    """
    from proxy_apply_plan import config_fingerprint
    config_fingerprint(config)
    if type(api_port) is not int or not 1 <= api_port <= 65535:
        raise ValueError('Invalid API listener')
    result = deepcopy(config)
    if 'api' in result or result['routing'].get('balancers'):
        raise ValueError('Existing API/balancer configuration requires migration')
    if any(item.get('proxySettings') or
           ((item.get('streamSettings') or {}).get('sockopt') or {}).get('dialerProxy')
           for item in result['outbounds']):
        raise ValueError('Chained handlers require a separate migration')
    tags = {item['tag'] for item in result['outbounds'] + result['inbounds']}
    if any(tag.startswith('bypass-') or '@' in tag for tag in tags):
        raise ValueError('Reserved runtime tag')
    if any(str(item.get('port')) == str(api_port) for item in result['inbounds']):
        raise ValueError('API listener conflicts with an existing inbound')
    managed = [item['tag'] for item in result['outbounds'] if item['tag'].startswith('proxy-')]
    targets = dict(targets or {tag: tag + '@initial.' for tag in managed})
    if (set(targets) != set(managed) or len(set(targets.values())) != len(targets) or
            any(not value.startswith(tag + '@') or not value.endswith('.')
                for tag, value in targets.items())):
        raise ValueError('Invalid generation mapping')
    original_default = result['outbounds'][0]['tag']
    result['api'] = {'tag': API_TAG, 'services': ['HandlerService', 'RoutingService']}
    result['inbounds'].append({
        'tag': API_INBOUND, 'listen': '127.0.0.1', 'port': api_port,
        'protocol': 'dokodemo-door', 'settings': {'address': '127.0.0.1'},
    })
    for item in result['outbounds']:
        if item['tag'] in targets:
            item['tag'] = targets[item['tag']]
    result['outbounds'].insert(0, {'tag': DEFAULT_GUARD, 'protocol': 'blackhole'})
    routing = result['routing']
    routing['balancers'] = [
        {'tag': balancer_tag(tag), 'selector': [targets[tag]], 'strategy': {'type': 'random'}}
        for tag in managed
    ]
    for rule in routing['rules']:
        if rule.get('outboundTag') in targets:
            rule['balancerTag'] = balancer_tag(rule.pop('outboundTag'))
    default_rule = {'type': 'field', 'network': 'tcp,udp'}
    if original_default in targets:
        default_rule['balancerTag'] = balancer_tag(original_default)
    else:
        default_rule['outboundTag'] = original_default
    routing['rules'].append(default_rule)
    routing['rules'].insert(0, {'type': 'field', 'inboundTag': [API_INBOUND], 'outboundTag': API_TAG})
    return result


def _read_balancer_reply(data):
    """Accept only Xray's small unary GetBalancerInfo reply, otherwise use CLI."""
    head, _, body = data.partition(b'\r\n\r\n')
    headers = head.lower().split(b'\r\n')
    length = int.from_bytes(body[1:5], 'big')
    msg = body[5:5 + length]
    trailers = body[5 + length:].lower().splitlines()
    if (not headers or headers[0].strip() != b'http/2 200' or
            b'content-type: application/grpc' not in headers or body[:1] != b'\0' or
            [v for v in trailers if v.startswith(b'grpc-status:')] != [b'grpc-status: 0'] or
            any(v not in (b'', b'grpc-message:', b'grpc-message: ', b'grpc-status: 0') for v in trailers)):
        raise ValueError

    # command.proto: balancer(1), override(5), target(2), principle_target(6).
    # No unknown fields, compressed messages or multi-byte lengths.
    def field(blob, tag):
        if len(blob) < 2 or blob[0] != tag or blob[1] >= 128 or len(blob) < 2 + blob[1]:
            raise ValueError
        return blob[2:2 + blob[1]], blob[2 + blob[1]:]

    balancer, rest = field(msg, 10)
    override, tail = field(balancer, 42)
    if rest:
        raise ValueError
    if tail:
        _, tail = field(tail, 50)
        if tail:
            raise ValueError
    if not override:
        return ''
    target, rest = field(override, 18)
    if rest or not target:
        raise ValueError
    return target.decode('utf8')


class XrayApi:
    def __init__(self, binary, *, port, directory, timeout=5, run=subprocess.run):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid API listener')
        self.binary, self.port = str(binary), port
        self.directory, self.timeout, self.run = Path(directory), timeout, run
        self._batch = None if run is subprocess.run and os.access('/opt/bin/curl', os.X_OK) else False

    @recovery_phase('cli')
    def _command(self, command, *args, config=None, validate=False):
        path = None
        try:
            if config is not None:
                fd, path = tempfile.mkstemp(prefix='candidate-', suffix='.json', dir=self.directory)
                with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                    json.dump(config, stream, allow_nan=False)
                args = (*args, path)
            argv = ([self.binary, 'run', '-test', '-c', path] if validate else
                    [self.binary, 'api', command, '--server=127.0.0.1:' + str(self.port),
                     '-timeout=' + str(self.timeout), *args])
            result = self.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=self.timeout + 2, check=False)
            if result.returncode != 0 or len(result.stdout) > 2 * 1024 * 1024:
                raise LiveApplyError('Xray operation failed; runtime must be inspected')
            return result.stdout
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            raise LiveApplyError('Xray operation did not complete') from None
        finally:
            if path is not None:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass

    @recovery_phase('validate')
    def validate(self, config):
        self._command('', config=config, validate=True)

    def outbounds(self):
        try:
            value = json.loads(self._command('lso'))
            items = value['outbounds']
            if not isinstance(items, list):
                raise ValueError
            return {item['tag']: item for item in items}
        except (ValueError, KeyError, TypeError):
            raise LiveApplyError('Xray outbound state is unavailable') from None

    def target(self, balancer):
        try:
            value = json.loads(self._command('bi', '-json', balancer))
            result = value['balancer']['override'].get('target', '')
            if not isinstance(result, str):
                raise ValueError
            return result
        except (ValueError, KeyError, TypeError):
            raise LiveApplyError('Xray route state is unavailable') from None

    def _read_targets(self, names):
        # Only fixed loopback reads. Keep writes and individual confirmations
        # on Xray's CLI. Never cache a route value between observations.
        if self._batch is not False and 2 <= len(names) <= 6:
            try:
                observed = self._batch_targets(names)
                if len(observed) != len(names) or observed.keys() != set(names):
                    raise ValueError
            except (ValueError, OSError, subprocess.SubprocessError):
                self._batch = False
            else:
                if self._batch is None:
                    reference = {tag: self.target(tag) for tag in names}
                    if reference != observed:
                        self._batch = False
                        raise LiveApplyError('Inconsistent Xray route observations')
                    self._batch = True
                return observed
        return {tag: self.target(tag) for tag in names}

    @recovery_phase('batch')
    def _batch_targets(self, names):
        url = f'http://127.0.0.1:{self.port}/xray.app.router.command.RoutingService/GetBalancerInfo'
        with tempfile.TemporaryDirectory(dir=self.directory) as work:
            args = ['/opt/bin/curl', '-q', '--fail-early']
            for index, tag in enumerate(names):
                value = tag.encode('ascii')
                if not 1 <= len(value) < 128:
                    raise ValueError
                message = bytes((10, len(value))) + value
                Path(work, f'in{index}').write_bytes(b'\0' + len(message).to_bytes(4, 'big') + message)
                if index:
                    args.append('--next')
                args.extend(['--http2-prior-knowledge', '--noproxy', '*', '--proto', '=http',
                             '-fsi', '--max-time', str(self.timeout), '--max-filesize', '1024',
                             '-H', 'Content-Type: application/grpc', '-H', 'te: trailers',
                             '--data-binary', f'@in{index}', '-o', f'out{index}', url])
            self.run(args, cwd=work, check=True, timeout=self.timeout + 2,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            result = {}
            for index, tag in enumerate(names):
                with open(Path(work, f'out{index}'), 'rb') as reply:
                    result[tag] = _read_balancer_reply(reply.read(2048))
            return result

    @recovery_phase('snapshot')
    def snapshot(self, balancers):
        """Private observable state. It contains credentials; never log it."""
        try:
            outbounds = self.outbounds()
            inbounds = json.loads(self._command('lsi'))['inbounds']
            rules = json.loads(self._command('lsrules'))
            if not isinstance(inbounds, list) or not isinstance(rules, dict):
                raise ValueError
            state = {
                'outbounds': outbounds,
                'inbounds': sorted(inbounds, key=lambda item: item['tag']),
                'rules': rules,
                'targets': self._read_targets(sorted(balancers)),
            }
            return state
        except (ValueError, KeyError, TypeError):
            raise LiveApplyError('Xray mutable state is unavailable') from None

    @staticmethod
    def fingerprint(state):
        canonical = json.dumps(state, sort_keys=True, separators=(',', ':'), allow_nan=False)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def observation(self, balancers):
        """Fingerprint observable mutable state; never expose handler settings."""
        return self.fingerprint(self.snapshot(balancers))

    def add(self, outbound):
        self._command('ado', config={'outbounds': [outbound]})

    @recovery_phase('select')
    def select(self, balancer, target):
        self._command('bo', '-b', balancer, target)
        if self.target(balancer) != target:
            raise LiveApplyError('Xray route change was not confirmed')

    def remove(self, tag):
        self._command('rmo', tag)
        if tag in self.outbounds():
            raise LiveApplyError('Xray handler removal was not confirmed')


def qualify_outbound(outbound):
    """Exact transport subset covered by the 26.2.6 laboratory matrix.

    Deployment must additionally coordinate sidecar services and guard the HY2
    destination cache. Alternative transports and chained handlers stay excluded.
    """
    stream = outbound.get('streamSettings') or {}
    protocol, security = outbound.get('protocol'), stream.get('security', 'none')
    if protocol == 'blackhole':
        return set(outbound).issubset({'tag', 'protocol'})
    if protocol == 'hysteria':
        mask = (stream.get('finalmask') or {}).get('udp', [])
        settings = outbound.get('settings') or {}
        hy = stream.get('hysteriaSettings') or {}
        return (stream.get('network') == 'hysteria' and security == 'tls' and
                settings.get('version') == hy.get('version') == 2 and
                isinstance(settings.get('address'), str) and bool(settings['address']) and
                type(settings.get('port')) is int and 1 <= settings['port'] <= 65535 and
                not (outbound.get('mux') or {}).get('enabled') and not outbound.get('proxySettings') and
                not stream.get('sockopt') and not (stream.get('finalmask') or {}).get('tcp') and
                all(item.get('type') == 'salamander' for item in mask) and
                set(hy).issubset({'version', 'auth'}))
    permitted = {'vless': ('none', 'tls', 'reality'), 'vmess': ('none', 'tls'),
                 'trojan': ('none', 'tls'), 'shadowsocks': ('none',)}
    if (security not in permitted.get(protocol, ()) or
            stream.get('network', 'tcp') not in ('tcp', 'raw') or
            outbound.get('proxySettings') or (stream.get('sockopt') or {}).get('dialerProxy')):
        return False
    mux = outbound.get('mux') or {}
    if mux.get('enabled') and protocol not in ('vless', 'vmess'):
        return False
    users = [user for server in (outbound.get('settings') or {}).get('vnext', [])
             for user in server.get('users', [])]
    if any(user.get('flow') not in (None, '', 'xtls-rprx-vision') for user in users):
        return False
    if any(user.get('flow') == 'xtls-rprx-vision' for user in users):
        return protocol == 'vless' and security in ('tls', 'reality') and not mux.get('enabled')
    return True


def switch_prepared_outbound(api, *, logical_tag, old_target, candidate, generation,
                             checkpoint, require_current, verify, persist,
                             current_identity, expected_identity):
    """Exercise reversible add/select/verify/persist on an attested generation.

    Executor owns the global lock. checkpoint() must be durable before network
    mutation; persist() must recover atomically on crash/disk failure and guard
    intent until it completes. Old handlers are retained for a caller-owned
    drain policy. No deletion or restart is attempted when state is uncertain.
    """
    if not qualify_outbound(candidate):
        raise LiveApplyError('Transport has not passed hot-apply qualification')
    if type(generation) is not int or generation < 1:
        raise ValueError('Invalid apply generation')
    new_target = logical_tag + '@g' + str(generation) + '.'
    balancer = balancer_tag(logical_tag)
    added = deepcopy(candidate)
    added['tag'] = new_target

    def check():
        require_current()
        if current_identity() != expected_identity:
            raise LiveApplyError('Xray process identity changed')

    check()
    existing = api.outbounds()
    if old_target not in existing or new_target in existing:
        raise LiveApplyError('Xray generation state differs from the attested snapshot')
    previous_override = api.target(balancer)
    if previous_override not in ('', old_target):
        raise LiveApplyError('Xray route differs from the attested snapshot')
    checkpoint('prepared', old_target, new_target)
    try:
        check()
        api.add(added)
        if new_target not in api.outbounds():
            raise LiveApplyError('Candidate handler was not confirmed')
        checkpoint('added', old_target, new_target)
        check()
        # The handler may have been added, but the old selector excludes its
        # complete generation tag. It cannot receive ordinary flows yet.
        api.select(balancer, new_target)
        checkpoint('selected', old_target, new_target)
        # Manual selection commits the requested route even while its server is
        # offline. API readback and durable persistence remain mandatory.
        if verify is not None and verify() is not True:
            raise LiveApplyError('Candidate data-plane verification failed')
        check()
        checkpoint('verified', old_target, new_target)
        persist(new_target)
        return new_target
    except PersistUncertain:
        checkpoint('recovery_required', old_target, new_target)
        raise LiveApplyError('Disk state is uncertain; explicit recovery is required') from None
    except Exception as cause:
        # An API timeout can occur after a successful mutation. Read back the
        # actual target before deciding what can safely be reversed.
        try:
            if current_identity() != expected_identity:
                raise LiveApplyError('Xray process changed during recovery')
            selected = api.target(balancer)
            if selected == new_target:
                # Restore the exact previous override, including the empty
                # value that means the fixed selector. Selecting old_target
                # instead would restore traffic but invalidate its receipt.
                api.select(balancer, previous_override)
            elif selected not in ('', old_target):
                raise LiveApplyError('A different route now owns this balancer')
            if new_target in api.outbounds():
                api.remove(new_target)
            checkpoint('rolled_back', old_target, new_target)
        except Exception:
            checkpoint('recovery_required', old_target, new_target)
            raise LiveApplyError('Apply incomplete; explicit recovery is required') from None
        raise LiveApplyError('Candidate was not applied; previous route restored') from cause


def local_switch_supported(binary, directory, *, timeout=8):
    """Exercise actual add, override, forwarding and retirement on loopback.

    No production config, credentials, ports or process control are involved.
    The caller caches only a successful result for this binary in RAM.
    """
    from contextlib import ExitStack
    import socket
    import time

    def listen():
        sock = stack.enter_context(socket.socket())
        sock.bind(('127.0.0.1', 0))
        sock.listen(2)
        sock.settimeout(2)
        return sock

    def outbound(tag, destination):
        return {'tag': tag, 'protocol': 'freedom',
                'settings': {'redirect': '127.0.0.1:' + str(destination.getsockname()[1])}}

    def check(destination):
        with socket.create_connection(('127.0.0.1', port), timeout=2) as client:
            client.sendall(b'x')
            with destination.accept()[0] as stream:
                stream.settimeout(2)
                if stream.recv(1) != b'x':
                    raise LiveApplyError('Local forwarding test failed')

    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=directory)))
        a, b, ingress, control = (listen() for _ in range(4))
        port, api_port = ingress.getsockname()[1], control.getsockname()[1]
        logical = {'log': {'loglevel': 'none'},
                   'inbounds': [{'tag': 'check', 'listen': '127.0.0.1', 'port': port,
                                 'protocol': 'dokodemo-door',
                                 'settings': {'address': '127.0.0.1', 'port': a.getsockname()[1]}}],
                   'outbounds': [outbound('proxy-test', a)],
                   'routing': {'rules': [{'type': 'field', 'inboundTag': ['check'],
                                          'outboundTag': 'proxy-test'}]}}
        path = folder / 'local.json'
        path.write_text(json.dumps(managed_config(logical, api_port=api_port)), encoding='utf-8')
        api = XrayApi(binary, port=api_port, directory=folder, timeout=2)
        ingress.close()
        control.close()
        process = subprocess.Popen([binary, 'run', '-c', str(path)], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=dict(os.environ, GOMAXPROCS='1'))
        try:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    with socket.create_connection(('127.0.0.1', api_port), timeout=.2):
                        break
                except OSError:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        return False
                    time.sleep(.05)
            tag = balancer_tag('proxy-test')
            first = api.snapshot([tag])
            if set(first['outbounds']) != {DEFAULT_GUARD, 'proxy-test@initial.'}:
                return False
            check(a)
            api.add(outbound('proxy-test@another.', b))
            api.select(tag, 'proxy-test@another.')
            check(b)
            api.select(tag, 'proxy-test@initial.')
            check(a)
            api.remove('proxy-test@another.')
            return process.poll() is None and set(api.outbounds()) == set(first['outbounds'])
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)


def qualify_local_core(binary, directory, version, *, available_kb):
    """Only successful probes survive a service restart, never a reboot or package change."""
    if not version.startswith(b'Xray '):
        return False
    stamp = Path(directory) / 'api-qualified'
    def signature():
        stat = os.stat(binary)
        identity = stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
        return hashlib.sha256(version + repr(identity).encode()).hexdigest()
    before = signature()
    if stamp.is_file() and not stamp.is_symlink() and stamp.read_bytes() == before.encode():
        return True
    if available_kb < 110 * 1024 or not local_switch_supported(binary, directory):
        return False
    if signature() != before:
        return False
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
        f.write(before.encode())
    os.replace(f.name, stamp)
    return True
