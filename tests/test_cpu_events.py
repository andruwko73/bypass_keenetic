"""Exercise deployed shell fragments with synthetic data and no router privileges."""
from pathlib import Path
import random
import shlex
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))
import route_intersections as routes
import service_routes

SCHED = (APP / 'S99unblock').read_text(encoding='utf-8')
HOOK = (APP / '100-redirect.sh').read_text(encoding='utf-8')
SETS = [name for pairs in routes.ROUTE_IPSET_SETS.values() for name, _ in pairs]
SETS += [name for group in routes.ROUTE_PRIORITY_IPSET_SETS.values()
         for name in set(group.values())]
BASH = shutil.which('bash') if sys.platform != 'win32' else shutil.which(
    'bash.exe', path=r'C:\Program Files\Git\bin')


def run(directory, source):
    if shutil.which('busybox'):
        cmd = ['busybox', 'ash']
    elif BASH:
        cmd = [BASH]
    else:
        pytest.skip('requires busybox ash or bash')
    (directory / 'job').write_bytes(source.encode('utf-8'))
    return subprocess.check_output(cmd + ['job'], cwd=directory, text=True, timeout=160 if sys.platform == "win32" else 60).splitlines()


def dump(entries):
    return ''.join(f'create {name} hash:net family inet\n' +
                   ''.join(f'add {name} {addr}\n' for addr in entries.get(name, []))
                   for name in sorted(SETS))


def sched():
    start = SCHED.index('portable_stream_signature()')
    end = SCHED.index('apply_vless_priority_domain_ips_if_due()', start)
    line = next(x for x in SCHED.splitlines() if x.startswith('ROUTE_IPSET_SIGNATURE_SETS='))
    return SCHED[start:end] + '\n' + line + """
ipset() { cat "$data"; return "${rc:-0}"; }
status_updated_at() { echo 1; }
route_content_signature() { echo "${cfg:-same}"; }
UNBLOCK_DIR=.
date() { echo "$clock"; }
DEDUP_FORCE_INTERVAL_SECONDS=900
RUNTIME_DEDUPE_STATE_FILE=state
"""


def test_set_names_match_analyzer():
    configured = next(x for x in SCHED.splitlines() if x.startswith('ROUTE_IPSET_SIGNATURE_SETS='))
    assert sorted(configured.split(':-')[1].split('}')[0].split()) == sorted(SETS)


def test_schedule_forced_deadline_and_failures(tmp_path):
    lines = []
    for i in range(17):
        (tmp_path / f's{i}').write_text(dump({'unblockvless': [f'192.0.2.{i}']}))
        lines.append(f'data=s{i} clock={1000+i*60}\ntick')
    result = run(tmp_path, sched() + """
tick() {
    if runtime_dedupe_due; then
        echo "$clock"
        mark_runtime_dedupe_done || exit 2
    fi
}
""" + '\n'.join(lines) + """
cfg=edited clock=1961
tick
clock=1930
tick
echo fake >>s16
clock=2900
tick
data=s1 rc=1
tick
rc=0
tick
""")
    assert result == ['1000', '1900', '1961', '1930', '2900']


def signatures(tmp_path, snapshots):
    for i, text in enumerate(snapshots):
        (tmp_path / f's{i}').write_bytes(text.encode())
    return run(tmp_path, sched() + f"""
for data in {' '.join('s'+str(i) for i in range(len(snapshots)))}; do
    digest=$(runtime_ipset_signature) && echo "$digest" || echo error
done
""")


def test_disjoint_proof_and_conservative_fallback(tmp_path):
    a, b, u = 'unblockvless', 'unblockvless2', 'unblockvless2udp'
    base = {a: ['192.0.2.1'], b: ['192.0.2.2']}
    other = {a: ['192.0.2.5'], b: ['192.0.2.2'], u: ['192.0.2.5']}
    source = dump(base)
    snapshots = [source, dump(other), dump({a: ['192.0.2.1'] * 2}),
                 dump({a: ['192.0.2.2'], b: ['192.0.2.2']}),
                 dump({**base, 'unblockvlesspriority': ['192.0.2.1']}),
                 dump({**base, 'unblockvless6': ['2001:db8::1']}),
                 source.replace('create unblockvless hash:net', 'create unblockvless list:set'),
                 source.replace('create unblockhy2 hash:net family inet\n', ''),
                 source + 'create unblockvless hash:net\n',
                 'add unblockvless 192.0.2.5\n', '', 'create bad\n']
    for value in ('192.0.2.0/24', '192.0.2.2/32', '192.0.2.2 nomatch', '192.0.2.999',
                  '192.0.2.02', '192.0.2.2-192.0.2.7'):
        snapshots.extend([dump({a: [value], b: [f'192.0.2.{i}']}) for i in (2, 3)])
    got = signatures(tmp_path, snapshots)
    assert got[0] == got[1] == got[2] != 'error'
    assert all(x not in (got[0], 'error') for x in got[3:8])
    assert got[8:12] == ['error'] * 4
    for i in range(12, len(got), 2):
        assert got[i] != got[i+1] and 'error' not in got[i:i+2]


def test_large_sets_fall_back_and_keep_order_independence(tmp_path):
    entries = [f'198.18.{i//256}.{i%256}' for i in range(10000)]
    def snapshot(items):
        return dump({'unblockvless': items})
    original, reverse, updated = signatures(tmp_path, [
        snapshot(entries), snapshot(entries[::-1]), snapshot(entries[1:])])
    assert original == reverse != 'error'
    assert original != updated != 'error'


def test_differential_against_full_analyzer(tmp_path):
    rng = random.Random(1108)
    snapshots = [dump({})]
    issues = [False]
    names = [name for pairs in routes.ROUTE_IPSET_SETS.values()
             for name, kind in pairs if kind != 'ipv6']
    for sample in range(24):
        members = {n: [f'192.0.2.{rng.randrange(1, 250)}' for _ in range(sample % 5)]
                   for n in names}
        if sample % 2:
            members[names[0]].append('198.51.100.1')
            members[names[2]].append('198.51.100.1')
        text = dump(members)
        snapshots.append(text)
        def read(*args, **kwargs):
            return SimpleNamespace(returncode=0, stdout=text)
        issues.append(bool(routes._runtime_ipset_intersections(run_command=read, strict=True)))
    got = signatures(tmp_path, snapshots)
    assert 'error' not in got
    assert [digest != got[0] for digest in got] == issues


@pytest.mark.parametrize('rc,text', [
    (1, dump({})), (0, ''), (0, 'add unblockvless 192.0.2.1'),
    (0, 'create unblockvless hash:net\n'),
])
def test_worker_rejects_incomplete_snapshot(rc, text):
    def failed(args, **kwargs):
        assert args == ['ipset', 'save']
        return SimpleNamespace(returncode=rc, stdout=text)
    with pytest.raises(RuntimeError):
        service_routes.cleanup_runtime_service_route_intersections(run_command=failed, strict=True)


def test_no_deletion_if_target_changed():
    def snapshot(args, **kwargs):
        assert args == ['ipset', 'save']
        return SimpleNamespace(returncode=0, stdout=dump({
            'unblockvless': ['192.0.2.1'], 'unblockvless2': ['192.0.2.1']}))
    pair = dict(loser_set='unblockvless', winner_set='unblockvless2', kind='tcp',
                loser_route='vless', winner_route='vless-2')
    with pytest.raises(RuntimeError, match='assignments changed'):
        service_routes._delete_runtime_pair_overlaps(
            pair, run_command=snapshot, strict=True, check_routes=lambda: False)

def redirect_job():
    before = HOOK[HOOK.index('redirect_signature()'):HOOK.index('cleanup_legacy_redirect_set()')]
    after = HOOK[HOOK.rindex('if [ "$redirect_failed" = 0 ]'):]
    return """#!/bin/sh
redirect_failed=0
redirect_state=stamp
REDIRECT_LOCK_DIR=.
UDP_POLICY_CONFIG=policy
UNBLOCK_DIR=.
ip() { echo br0; }
ipset() { cat sets; return "${fail:-0}"; }
dump_rules() { cat rules; }
""" + before.replace('iptables-save', 'dump_rules').replace(
        '/proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established', 'timeout'
    ).replace('/proc/uptime', 'clock') + 'echo apply\n' + after


def test_redirect_synthetic_bursts_and_repair(tmp_path):
    (tmp_path / 'timeout').write_text('3600')
    (tmp_path / 'rules').write_text('*nat\n:INPUT ACCEPT [0:0]\n-A INPUT -j TEST\nCOMMIT\n')
    (tmp_path / 'sets').write_text('create unblockvless hash:net\nadd unblockvless 192.0.2.1\n')
    (tmp_path / 'clock').write_text('100.4 0\n')
    job = redirect_job()
    def apply(expected):
        assert run(tmp_path, job) == (['apply'] if expected else [])
    apply(True)
    (tmp_path / 'clock').write_text('101.0 0\n')
    (tmp_path / 'sets').write_text('create unblockvless hash:net\nadd unblockvless 192.0.2.2\n')
    apply(False)
    (tmp_path / 'clock').write_text('129.0 0\n')
    (tmp_path / 'rules').write_text('*nat\n:INPUT ACCEPT [11:93]\n-A INPUT -j TEST\nCOMMIT\n')
    apply(False)
    (tmp_path / 'clock').write_text('130.0 0\n')
    apply(True)
    (tmp_path / 'rules').write_text('*nat\n:INPUT ACCEPT [11:93]\nCOMMIT\n')
    apply(True)
    (tmp_path / 'sets').write_text('create unblockvless hash:net\n')
    apply(True)
    for name in ('unblockvlesspriority', 'bypass_call_signal_sh', 'bypass_call_clients_sh'):
        for i in (1, 2):
            (tmp_path / 'sets').write_text(f'create {name} hash:net\nadd {name} 192.0.2.{i}\n')
            apply(True)
    (tmp_path / 'rules').write_text('*nat\n:INPUT ACCEPT [11:93]\n')
    apply(True)
    assert not (tmp_path / 'stamp').exists()
    (tmp_path / 'rules').write_text('*nat\nCOMMIT\n')
    assert run(tmp_path, 'fail=1\n' + job) == ['apply']
    assert not (tmp_path / 'stamp').exists()


def test_event_during_catch_up_gets_a_final_pass(tmp_path):
    # Reproduce a third arrival while applying the queued second generation.
    # No iptables calls. Only invoke the real finish path inside this folder.
    block = HOOK[HOOK.index('finish_redirect()'):HOOK.index("trap 'exit 1' INT TERM")]
    job = """
REDIRECT_LOCK_DIR=owner
redirect_pending=pending
redirect_lock_acquired=1
mkdir owner || exit 2
echo run >>runs
if [ "$(wc -l <runs)" -le 2 ]; then mkdir pending || exit 3; fi
""" + block + """
exit 0
"""
    run(tmp_path, job)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if (tmp_path / 'runs').read_text().splitlines() == ['run'] * 3 and not (tmp_path / 'owner').exists():
            break
        time.sleep(0.1)
    assert (tmp_path / 'runs').read_text().splitlines() == ['run'] * 3
    assert not (tmp_path / 'pending').exists()
    assert not (tmp_path / 'owner').exists()

@pytest.mark.skipif(sys.platform != 'linux' or not shutil.which('busybox'),
                    reason='Linux child CPU accounting and BusyBox ash')
def test_three_scheduler_windows_and_redirect_bursts(tmp_path):
    """Compare switch positions in an isolated harness, without wall-time gates."""
    import resource
    import statistics

    def measured(script):
        def cpu():
            usage = resource.getrusage(resource.RUSAGE_CHILDREN)
            return usage.ru_utime + usage.ru_stime
        before = cpu()
        result = run(tmp_path, script)
        return cpu() - before, len(result)

    # Identical 900-second windows in virtual time, one address change per
    # minute. Execute the real worker import and analysis on synthetic data.
    (tmp_path / 'worker.py').write_text("""
from types import SimpleNamespace
from pathlib import Path
import service_routes
def read(args, **kwargs):
    assert args == ['ipset', 'save']
    return SimpleNamespace(returncode=0, stdout=Path('sets').read_text())
service_routes.cleanup_runtime_service_route_intersections(run_command=read, strict=True)
print('worker')
""")
    for i in range(16):
        (tmp_path / f's{i}').write_text(dump({
            'unblockvless': [f'192.0.2.{i}'],
            'unblockvless2': [f'198.51.100.{j}' for j in range(1, 128)],
        }))
    base = sched() + """
rm -f state
for step in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    data=s$step
    clock=$((1000 + step * 60))
    if runtime_dedupe_due; then
        cp "$data" sets || exit 2
        PYTHONPATH="$app" "$python" -B worker.py || exit 2
        mark_runtime_dedupe_done || exit 2
    fi
done
"""
    scheduler = f'app={shlex.quote(str(APP))}\npython={shlex.quote(sys.executable)}\n' + base
    (tmp_path / 'rules').write_text('*nat\n:INPUT ACCEPT [0:0]\nCOMMIT\n')
    (tmp_path / 'clock').write_text('100.0 0\n')
    (tmp_path / 'timeout').write_text('3600')
    (tmp_path / 'hook').write_text(redirect_job())
    burst = """
rm -f stamp
step=0
while [ "$step" -lt 100 ]; do
    step=$((step+1))
    printf 'create unblockvless hash:net\\nadd unblockvless 192.0.2.%s\\n' "$step" >sets
    busybox ash hook || exit 2
done
"""
    for name, source, flag, counts in [
        ('scheduler', scheduler, 'BYPASS_RUNTIME_DEDUPE_FAST', (16, 2)),
        ('redirect-decision', burst, 'BYPASS_REDIRECT_DYNAMIC_SETS', (100, 1)),
    ]:
        costs = {0: [], 1: []}
        for enabled in (0, 1, 1, 0, 0, 1):
            elapsed, calls = measured(f'export {flag}={enabled}\n' + source)
            assert calls == counts[enabled], (name, enabled, calls)
            costs[enabled].append(elapsed)
        print(name, 'CPU seconds (control / optimized)',
              *(round(statistics.median(costs[i]), 4) for i in (0, 1)),
              'worker or apply counts', counts)


def test_installer_port_digits_are_values_not_parts_of_option_names(tmp_path):
    script = (APP.parent / 'script.sh').read_text(encoding='utf-8')
    reader = script[script.index('config_get() {'):script.index('detect_ipset_type()')]
    (tmp_path / 'config').write_bytes(b"""localporthysteria2 = '10840'  # service 2
localporthysteria2_transparent = "21841" # UDP
localporthysteria2_tproxy=11840
localportvless = '10811'
bad2 = 'no port 1234'
range2 = 65536
empty2 = '' # 54321
numeric2 = 0
browser_port = 8080
""".replace(b'\n', b'\r\n'))
    values = run(tmp_path, reader + """
BOT_CONFIG_PATH=config
for key in localporthysteria2 localporthysteria2_transparent localporthysteria2_tproxy localportvless bad2 range2 empty2 numeric2 browser_port missing2; do
    config_get "$key" 4242
    echo
done
BOT_CONFIG_PATH=absent
config_get localporthysteria2 10840
echo
""")
    assert values == ['10840', '21841', '11840', '10811', '4242', '4242', '4242',
                      '4242', '8080', '4242', '10840']


def test_installer_preserves_both_transparent_redirects(tmp_path):
    script = (APP.parent / 'script.sh').read_text(encoding='utf-8')
    reader = script[script.index('config_get() {'):script.index('detect_ipset_type()')]
    setup = '\n'.join(line for line in script.splitlines()
                      if line.startswith(('localporthysteria2=', 'localporthysteria2_transparent=')))
    for target in ('/opt/etc/ndm/netfilter.d/100-redirect.sh', '$stage_dir/100-redirect.sh'):
        edits = '\n'.join(line for line in script.splitlines()
                          if 'sed -i "s/1084' in line and target in line)
        assert setup and len(edits.splitlines()) == 2
        (tmp_path / 'config').write_text("localporthysteria2='20840'\nlocalporthysteria2_transparent='20841'\n")
        (tmp_path / 'redirect').write_bytes(HOOK.encode())
        run(tmp_path, reader + 'BOT_CONFIG_PATH=config\n' + setup + '\n' +
            edits.replace(target, './redirect') + '\n')
        installed = (tmp_path / 'redirect').read_text(encoding='utf-8')
        assert installed == HOOK.replace('10840', '20840').replace('10841', '20841')
        planner = installed[installed.index('protocol_redirect_plan()'):installed.index('reconcile_protocol_redirects()')]
        plan = run(tmp_path, planner.replace('iptables-save', 'snapshot') + """
snapshot() { printf '*nat\\n:PREROUTING ACCEPT [0:0]\\nCOMMIT\\n'; }
hysteria2_key_path=present
protocol_redirect_plan vless
""")
        assert [x.split()[2:] for x in plan if 'unblockhy2' in x] == [
            ['udp', 'unblockhy2', '20841'], ['tcp', 'unblockhy2', '20841']]


def test_guard_detects_active_socks_port_with_digits(tmp_path):
    guard = (APP / 'update_runtime_guard.sh').read_text(encoding='utf-8')
    reader = guard[guard.index('bypass_config_port()'):guard.index('bypass_socks_ready()')]
    reader = reader.replace('/opt/etc/bot_proxy_mode', './mode')
    (tmp_path / 'config').write_bytes(b"""localportvless2 = '20813' # VLESS 2
localporthysteria2 = "20840"
localportvless=10811
localportvmess=70000
localportsh_bot = 0
localporttrojan_bot = '' # 2
""".replace(b'\n', b'\r\n'))
    assert run(tmp_path, reader + """
BYPASS_BOT_CONFIG_PATH=config
for mode in vless2 hysteria2 vless vmess shadowsocks trojan; do
    echo "$mode" >mode
    bypass_active_socks_port
done
: >config
for mode in vless2 hysteria2; do
    echo "$mode" >mode
    bypass_active_socks_port
done
""") == ['20813', '20840', '10811', '10810', '10820', '10830', '10813', '10840']


def test_cleanup_of_legacy_hysteria2_port_is_scoped(tmp_path):
    planner = HOOK[HOOK.index('protocol_redirect_plan()'):HOOK.index('reconcile_protocol_redirects()')]
    shell = """
snapshot() {
    echo '*nat'
    echo ':PREROUTING ACCEPT [0:0]'
    for proto in tcp udp; do
        for set in unblockhy2 other; do
            echo "-A PREROUTING -p $proto -m set --match-set $set dst -j REDIRECT --to-ports 2"
        done
    done
    echo COMMIT
}
hysteria2_key_path=test
protocol_redirect_plan vless
"""
    for port in ['10841', '20841']:
        plan = run(tmp_path, planner.replace('iptables-save', 'snapshot').replace('10841', port) + shell)
        assert [line for line in plan if line.startswith('D ')] == [
            'D 0 tcp unblockhy2 2', 'D 0 udp unblockhy2 2']
        assert [line.split()[2:] for line in plan if line.startswith('I ') and 'unblockhy2' in line] == [
            ['udp', 'unblockhy2', port], ['tcp', 'unblockhy2', port]]


def test_mixed_subnets_ignore_only_unrelated_host_churn(tmp_path):
    a, b, u = 'unblockvless', 'unblockvless2', 'unblockvlessudp'
    fixed = {a: ['10.44.0.0/16', '198.51.100.4', '203.0.113.7'],
             b: ['198.51.100.4', '192.0.2.0/24'], u: ['192.0.2.12']}
    changed = {**fixed, a: fixed[a][:-1] + ['203.0.113.8']}
    cases = [fixed, changed, {**fixed, b: list(reversed(fixed[b]))},
             {**fixed, a: fixed[a] + ['192.0.2.1']},
             {**fixed, b: fixed[b] + ['10.44.255.255']},
             {**fixed, b: fixed[b] + ['203.0.113.7']},
             {**fixed, b: fixed[b][1:]},
             {**fixed, b: ['198.51.100.4', '192.0.2.0/25']},
             {**fixed, 'unblockvlesspriority': ['203.0.113.7']},
             {**fixed, 'unblockvless6': ['2001:db8::1']}]
    got = signatures(tmp_path, [dump(x) for x in cases])
    assert 'error' not in got
    assert got[0] == got[1] == got[2]
    assert all(x != got[0] for x in got[3:])


def test_mixed_schedule_and_deadline(tmp_path):
    commands = []
    for n in range(17):
        entries = {'unblockvless': ['10.77.0.0/16', '192.0.2.3', f'203.0.113.{n}'],
                   'unblockvless2': ['192.0.2.3']}
        (tmp_path / f's{n}').write_bytes(dump(entries).encode())
        commands.append(f'data=s{n} clock={1000+n*60}\ntick')
    script = sched() + """
tick() {
    if runtime_dedupe_due; then
        echo "$clock"
        mark_runtime_dedupe_done || exit 2
    fi
}
""" + '\n'.join(commands)
    assert run(tmp_path, 'BYPASS_RUNTIME_DEDUPE_FAST=0\n' + script) == [
        str(1000+n*60) for n in range(17)]
    (tmp_path / 'state').unlink()
    assert run(tmp_path, script) == ['1000', '1900']


def test_batched_hashes_match_individual_content_and_reject_short_reads(tmp_path):
    reader = SCHED.split('\ncase "$1" in\n', 1)[0]
    inputs = ['one list', 'two', 'three', 'four', 'five', 'six']
    for index, name in enumerate(inputs):
        (tmp_path / name).write_bytes(b'x' * index)
    actual = run(tmp_path, reader + r"""
set -- 'one list' two three four five six
reference=$(for name in "$@"; do sha256sum "$name"; done | portable_stream_signature)
sha256sum() {
    if [ "$#" -gt 0 ]; then echo call >>calls; fi
    command sha256sum "$@"
}
test "$reference" = "$(route_content_signature "$@")" || exit 2
wc -l <calls
if route_content_signature "$@" missing; then exit 3; fi
sha256sum() { command sha256sum "$1"; }
if route_content_signature "$@"; then exit 4; fi
sha256sum() { return 1; }
if route_content_signature "$@"; then exit 5; fi
echo ok
""")
    assert [s.strip() for s in actual] == ['1', 'ok']


def test_overlap_boundaries_and_transport_isolation(tmp_path):
    import ipaddress
    pairs = []
    for n in (0, 7, 8, 9, 15, 16, 17, 23, 24, 25, 31, 32):
        network = ipaddress.ip_network(f'10.82.127.65/{n}', strict=False)
        for addr in {network.network_address, network.broadcast_address}:
            a = {'unblocktroj': [str(network)], 'unblockvmess': ['240.0.0.1']}
            b = {**a, 'unblockvmess': ['240.0.0.1', str(addr)]}
            pairs.extend([dump(a), dump(b)])
    got = signatures(tmp_path, pairs)
    assert 'error' not in got
    assert all(a != b for a, b in zip(got[::2], got[1::2]))
    covered = {'unblockvless': ['192.0.2.0/24'], 'unblockvmessudp': ['192.0.2.5']}
    same_transport = {**covered, 'unblockvlessudp': ['192.0.2.0/24']}
    cases = [dump(covered), dump({**covered, 'unblockvmessudp': ['192.0.2.7']}),
             dump(same_transport), dump({**same_transport, 'unblockvmessudp': ['192.0.2.7']})]
    a, b, c, d = signatures(tmp_path, cases)
    assert a == b and c != d and 'error' not in (a, b, c, d)


def test_host_inside_own_prefix_and_shared_prefix(tmp_path):
    def group(addr, another):
        return dump({'unblocksh': ['10.0.0.0/8', '10.8.2.0/24', addr],
                     'unblockvless2': another})
    got = signatures(tmp_path, [group(host, others)
        for others in ([], ['10.8.2.0/24'], ['10.8.0.0/16'], ['10.0.0.0/8'],
                       ['10.8.2.19'], ['10.8.2.0/33'])
        for host in ['10.8.2.19', '10.8.2.20']])
    assert 'error' not in got and got[0] == got[1]
    assert all(x != y for x, y in zip(got[2::2], got[3::2]))


def test_deletions_require_recheck_even_if_dns_readds_same_conflict(tmp_path):
    block = SCHED[SCHED.index('run_runtime_dedupe() {'):SCHED.index('run_scheduler_loop() {')]
    worker = SCHED.split('from service_routes import verified_runtime_cleanup', 1)[1]
    worker = worker.split('\nPY\n', 1)[0]
    with pytest.raises(SystemExit) as changed:
        exec(worker, {'sys': SimpleNamespace(argv=['-', 'unused', 'one two', '1', '']),
                      'verified_runtime_cleanup': lambda names, initial: ({'deleted_members': 1}, None)})
    assert changed.value.code == 3
    lines = run(tmp_path, block + """
DEDUP_INTERVAL_SECONDS=60
RUNTIME_DEDUPE_STATE_FILE=state
acquire_runtime_dedupe_lock() { return 0; }
cleanup_runtime_dedupe_lock() { :; }
runtime_dedupe_due() { return 0; }
apply_vless_priority_domain_ips_if_due() { :; }
mark_runtime_dedupe_done() { echo done >state; }
run_service_runtime_dedupe() { return "$rc"; }
echo pending >state
rc=3
run_runtime_dedupe
test ! -e state || exit 2
rc=0
run_runtime_dedupe
cat state
""")
    assert lines == ['done']


def test_mobile_push_snapshot_limits_probes_and_preserves_operations(tmp_path):
    ports = HOOK[HOOK.index('mobile_push_direct_ports()'):HOOK.index('mobile_push_port_is_direct()')]
    block = HOOK[HOOK.index('mobile_push_redirect_candidates()'):HOOK.index('remove_vless_tcp_forward_guard()')]
    # Use only simulated kernel state. A duplicate can still be present
    # between reading the snapshot and checking the actual rule.
    shell = ports + block.replace('iptables-save -t nat', 'dump_nat -t nat') + """
ensure_mobile_push_conntrack_timeout() { :; }
telegram_route_protocol() { echo vless; }
telegram_call_target_port() { echo 10812; }
dump_nat() { cat snapshot; return "$status"; }
delete_redirect_rule() {
    echo "delete $*"
    left=$((left-1))
}
iptables() {
    case "$*" in
        *"-C PREROUTING"*"--match-set "*)
            calls=$((calls+1))
            case "$*" in
                *"--match-set unblockvless2 dst --dport 5223 -j REDIRECT --to-ports 10814")
                    [ "$left" -gt 0 ]; return ;;
            esac
            return 1 ;;
        *"-C PREROUTING"*) return 1 ;;
        *"-I PREROUTING"*) echo "insert $*" ;;
        *) exit 11 ;;
    esac
}
calls=0
refresh_mobile_push_priority
echo "$calls"
"""
    header = '*nat\n:PREROUTING ACCEPT [0:0]\n'
    rule = ('-A PREROUTING -p tcp -m set --match-set unblockvless2 dst '
            '-m tcp --dport 5223 -j REDIRECT --to-ports 10814\n')
    other = rule.replace('unblockvless2', 'unblockvless').replace('5223', '5222')
    def apply(data, status=0, left=2):
        (tmp_path / 'snapshot').write_bytes(data.encode())
        lines = run(tmp_path, f'status={status} left={left}\n' + shell)
        return lines[:-1], int(lines[-1])
    data = header + rule * 2 + other + 'COMMIT\n'
    expected, slow_checks = apply(data, status=1)
    assert slow_checks == 182
    assert sum(x.startswith('delete ') for x in expected) == 2
    assert sum(x.startswith('insert ') for x in expected) == 10
    assert apply(data) == (expected, 4)
    assert apply(data, left=0) == (expected[2:], 2)
    assert apply(header + 'COMMIT\n', left=0) == (expected[2:], 0)
    six = header + ''.join(other.replace('unblockvless', name) for name in (
        'unblockvless', 'unblockvless2', 'unblocksh', 'unblockvmess', 'unblocktroj',
        'unblockhy2')) + 'COMMIT\n'
    assert apply(six, left=0) == (expected[2:], 6)
    assert apply(six, status=1, left=0) == (expected[2:], 180)
    for broken in [header + other, '*nat\nCOMMIT\n', header + 'malformed\nCOMMIT\n',
                   data.replace('--dport', '--destination-port'),
                   header + rule.replace('10814', '10814-10815') + 'COMMIT\n']:
        assert apply(broken) == (expected, slow_checks)


@pytest.mark.parametrize('interference', ['none', 'dns', 'foreign', 'priority', 'failed'])
@pytest.mark.parametrize('reuse', [False, True])
def test_scheduler_verifies_exact_postimage(monkeypatch, interference, reuse):
    headers = 'create a hash:net\ncreate b hash:net\ncreate priority hash:net\n'
    original = headers + 'add a 192.0.2.1\nadd b 192.0.2.1\n'
    final = headers + 'add b 192.0.2.1\n'
    final += {'dns': 'add a 192.0.2.1\n', 'foreign': 'add a 192.0.2.2\n',
              'priority': 'add priority 192.0.2.1\n'}.get(interference, '')
    replies = iter(['', final] if reuse else [original, '', final])

    def command(argv, **kwargs):
        return SimpleNamespace(stdout=next(replies), returncode=int(interference == 'failed' and argv[1] == 'del'))

    def cleanup(*, strict, run_command, delete_batch, read_members):
        assert strict
        run_command(['ipset', 'save'])
        rc = run_command(['ipset', 'del', 'a', '192.0.2.1']).returncode
        return {'deleted_members': 1 - rc, 'failed_members': rc}

    monkeypatch.setattr(service_routes, 'cleanup_runtime_service_route_intersections', cleanup)
    _, result = service_routes.verified_runtime_cleanup(
        ['a', 'b', 'priority'], run_command=command, initial=original if reuse else None)
    assert result == (final if interference == 'none' else None)


def test_matching_push_priority_skips_all_iptables_writes(tmp_path):
    ports = HOOK[HOOK.index('mobile_push_direct_ports()'):HOOK.index('mobile_push_port_is_direct()')]
    block = HOOK[HOOK.index('mobile_push_redirect_candidates()'):HOOK.index('remove_vless_tcp_forward_guard()')]
    source = ports + block.replace('iptables-save -t nat', 'cat snapshot') + '''
ensure_mobile_push_conntrack_timeout() { :; }
telegram_route_protocol() { echo vless; }
telegram_call_target_port() { echo 10812; }
iptables() { echo called; return 1; }
refresh_mobile_push_priority
echo finished
'''
    sets = ['unblockhy2', 'unblocktroj', 'unblockvless2', 'unblockvless', 'unblockvmess', 'unblocksh']
    rules = [f'-A PREROUTING -p tcp -m set --match-set {name} dst -m tcp --dport 5222 -j REDIRECT --to-ports 10812'
             for name in sets]
    rules.extend(f'-A PREROUTING -p tcp -m tcp --dport {p} -j RETURN' for p in (5230, 5229, 5228, 5223))
    header = '*nat\n:PREROUTING ACCEPT [0:0]\n-A PREROUTING -p udp -j RETURN\n'
    header += '-A PREROUTING -d 192.0.2.1/32 -p udp -m udp --dport 53 -j RETURN\n'
    shadow = '-A PREROUTING -d 192.0.2.1/32 ! -p udp -j RETURN'
    for sample in (rules, rules[::-1], rules + rules[:1], rules[1:], [shadow] + rules):
        (tmp_path / 'snapshot').write_text(header + '\n'.join(sample) + '\nCOMMIT\n')
        assert (run(tmp_path, source) == ['finished']) == (sample == rules)


def test_dedupe_cheap_check_same_size_change_and_failure(tmp_path):
    a = dump({'unblockvless': ['198.51.100.1'], 'unblockvless2': ['198.51.100.2']})
    b = a.replace('198.51.100.2', '198.51.100.1')
    (tmp_path / 'a').write_text(a)
    (tmp_path / 'b').write_text(b)
    calls = 'create bypass_call_signal_vless hash:net timeout 14400\nadd bypass_call_signal_vless 192.0.2.1 timeout '
    calls = 'create guest hash:mac\nadd guest 02:00:00:00:00:' + '{}' + '\n' + calls
    for fname, data, timeout in [('a', a, '99'), ('c', a, '98'), ('b', b, '97')]:
        (tmp_path / fname).write_text(data + calls.format(timeout) + timeout + '\n')
    (tmp_path / 'private').mkdir()
    result = run(tmp_path, sched().replace('ulimit -f 1024', ':').replace(
        'runtime_ipset_save_signature() (', 'runtime_ipset_save_signature() (\n    echo run >> analysis'
    ) + """
dedupe_locked=1
RUNTIME_DEDUPE_LOCK_DIR=private
for data in a c b b; do
    value=$(runtime_ipset_signature) || exit 1
    echo "$value"
done
rc=1
value=$(runtime_ipset_signature) && exit 2
echo rejected
""")
    assert result[0] == result[1] != result[2] == result[3]
    assert result[4] == 'rejected'
    assert len((tmp_path / 'analysis').read_text().splitlines()) == 3
    assert '198.51.100' not in (tmp_path / 'state.input').read_text()
    assert not list((tmp_path / 'private').iterdir())


def test_scheduler_yields_but_never_owns_network_lock(tmp_path):
    block = SCHED[SCHED.index('run_runtime_dedupe() {'):SCHED.index('run_scheduler_loop() {')]
    result = run(tmp_path, block + """
REDIRECT_LOCK_DIR=network
DEDUP_INTERVAL_SECONDS=60
acquire_runtime_dedupe_lock() { echo acquired; }
cleanup_runtime_dedupe_lock() { echo released; }
runtime_dedupe_due() { return 0; }
run_service_runtime_dedupe() { echo worker; }
mark_runtime_dedupe_done() { echo done; }
apply_vless_priority_domain_ips_if_due() { :; }
sleep() { echo wait; }
mkdir network
run_runtime_dedupe
rmdir network || exit 2
run_runtime_dedupe
""")
    assert result == ['wait'] * 8 + ['acquired', 'worker', 'done', 'released']


def test_mangle_reset_duplicate_and_real_damage(tmp_path):
    # Invoke the actual dispatcher, including lock and signature code. Only
    # the network tools are doubles. The fixture models the postimage after
    # the last required mangle jump, not a blanket success on command return.
    source = HOOK.replace('ip6tables-save', 'dump6').replace('iptables-save', 'dump4')
    source = source.replace('/proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established',
                            'timeout').replace('/proc/uptime', 'clock')
    source = source.replace('/opt/', './opt/').replace('/proc/net/', './proc_net/')
    # Keep both the version query and the batch fallback inside the fixture.
    source = source.replace('restore=iptables-restore', 'restore=mock_restore')
    fixture = r"""
export REDIRECT_LOCK_DIR=lock
UNBLOCK_DIR=.
type=iptables
table=mangle
BYPASS_TELEGRAM_CALL_LEARNING_ENABLED=1
BYPASS_TELEGRAM_CALL_TPROXY_ENABLED=1
BYPASS_TELEGRAM_CALL_ROUTE_VLESS=1
BYPASS_CHROME_REMOTE_DESKTOP_TPROXY_ENABLED=0
DNSMASQ_OUTPUT_FILE=generated
ip() {
    case "$1" in
        -4) echo "inet 192.0.2.1/24" ;;
        rule) echo 'fwmark 0x71 lookup 100' ;;
        route) echo 'local default dev lo' ;;
    esac
}
ipset() {
    case "$1" in
        save)
            echo 'create unblockvless hash:net'
            echo 'create unblockvless6 hash:net family inet6'
            echo 'create unblockvlesspriority hash:net'
            echo 'create bypass_call_clients_vless hash:ip'
            for name in bypass_tg_call_signal sh vmess vless vless2 troj hy2; do
                [ "$name" = bypass_tg_call_signal ] || name=bypass_call_signal_$name
                echo "create $name hash:net"
                case "$name" in
                    bypass_tg_call_signal|bypass_call_signal_vless)
                        for prefix in 91.108.0.0/16 149.154.160.0/20 95.161.64.0/20; do
                            echo "add $name $prefix"
                        done ;;
                esac
            done
            echo 'create guest hash:mac'
            echo 'create guest_iface hash:net,iface'
            echo 'create guests hash:ip'
            echo 'create indirect hash:net'
            if [ -e reversed ]; then
                echo 'add indirect 192.0.2.9'
                echo 'add indirect 192.0.2.6'
            else
                echo 'add indirect 192.0.2.6'
                echo 'add indirect 192.0.2.9'
            fi
            if [ -f current ]; then cat current; fi
            if [ -f policy_edit ]; then echo 'add bypass_call_signal_vless 192.0.2.0/25'; fi
            ;;
        list) echo 'Number of entries: 1' ;;
        *) echo set >>operations ;;
    esac
}
mock_restore() { cat >/dev/null; return 1; }
iptables() {
    if [ "$1" = -V ]; then echo mock; return 0; fi
    case " $* " in
        *" -C "*) return 1 ;;
        *" -t mangle "*)
            echo mangle >>operations
            if [ -e restored ]; then rm -f reorder; fi
            case "$*" in
                *"-I PREROUTING "*" -j BYPASS_TG_CALL_TPROXY")
                    [ -e broken ] || echo ready >state ;;
            esac ;;
        *) echo other >>operations ;;
    esac
}
ip6tables() { case " $* " in *" -C "*) return 1 ;; esac; echo other >>operations; }
dump6() {
    printf '*filter\n:FORWARD ACCEPT [0:0]\n'
    for proto in tcp udp; do
        echo "-A FORWARD -p $proto -m set --match-set unblockvless6 dst -m $proto --dport 443 -j DROP"
    done
    echo COMMIT
}
dump4() {
    if [ "$2" = nat ]; then
        echo '*nat'
        echo ':PREROUTING ACCEPT [0:0]'
        for pair in udp:vlesspriority:10812 tcp:vlesspriority:10812 tcp:vless:10812 udp:vless:10812 \
                    udp:troj:10829 tcp:troj:10829 udp:vmess:10815 tcp:vmess:10815 udp:sh:1082 tcp:sh:1082; do
            proto=${pair%%:*}; rest=${pair#*:}
            echo "-A PREROUTING -p $proto -m set --match-set unblock${rest%:*} dst -j REDIRECT --to-ports ${rest#*:}"
        done
        echo COMMIT
        return
    fi
    printf '*filter\n:FORWARD ACCEPT [0:0]\nCOMMIT\n'
    printf '*nat\n:PREROUTING ACCEPT [0:0]\n'
    if [ -f reorder ]; then echo '-A PREROUTING -p tcp -j RETURN'; fi
    printf 'COMMIT\n*mangle\n:PREROUTING ACCEPT [0:0]\n'
    if grep -q ready state; then
        echo '-A PREROUTING -p tcp -j BYPASS_TG_CALL_LEARN'
        echo '-A PREROUTING -p udp -j BYPASS_TG_CALL_TPROXY'
        echo '-A BYPASS_TG_CALL_TPROXY -p udp -j TPROXY --on-port 11812'
    fi
    echo COMMIT
}
modprobe() { return 1; }
insmod() { return 1; }
"""
    (tmp_path / 'timeout').write_text('3600')
    (tmp_path / 'proc_net').mkdir()
    (tmp_path / 'proc_net/ip_tables_matches').write_text('socket\n')
    (tmp_path / 'proc_net/ip_tables_targets').write_text('TPROXY\n')
    state = tmp_path / 'state'
    def check(clock, reset=False):
        if reset:
            state.write_text('reset')
        actions = tmp_path / 'operations'
        actions.write_text('')
        (tmp_path / 'clock').write_text(f'{clock}.0 0\n')
        run(tmp_path, fixture + source)
        assert not (tmp_path / 'lock').exists()
        return set(actions.read_text().splitlines())
    state.write_text('ready')
    (tmp_path / 'generated').write_text('ipset=/calls.example/unblockvless,bypass_call_signal_vless\n')
    assert 'other' in check(100)
    assert not check(101)
    (tmp_path / 'current').write_text(
        'add unblockvless6 2001:db8::1\nadd unblockvlesspriority 192.0.2.3\n'
        'add bypass_call_clients_vless 192.0.2.5\n')
    with (tmp_path / 'current').open('a') as f:
        f.write('add bypass_call_signal_vless 192.0.2.66\n'
                'add guest 02:00:00:00:00:01\nadd guest_iface 198.51.100.0/24,br0\n'
                'add guests 192.0.2.43\n')
    (tmp_path / 'reversed').touch()
    assert check(399, True) == {'mangle'}
    assert not check(403)
    assert check(404, True) == {'mangle'}
    assert not check(405)
    assert (tmp_path / 'lock.stats').read_text().split()[:4] == ['1', '2', '3', '0']
    # Repaired table is byte-for-byte the last proven layout. Only then
    # may the next invocation reuse it after a full pass.
    (tmp_path / 'restored').touch()
    (tmp_path / 'reorder').touch()
    assert 'other' in check(405, True)
    assert not check(405)
    assert 'ipv4 1' in (tmp_path / 'lock.causes').read_text()
    (tmp_path / 'restored').unlink()
    (tmp_path / 'policy_edit').touch()
    assert 'other' in check(405, True)
    assert 'other' in check(405)
    (tmp_path / 'broken').touch()
    assert 'other' in check(406, True)
    assert not (tmp_path / 'lock.state').exists()
    (tmp_path / 'broken').unlink()
    state.write_text('ready')
    assert 'other' in check(409)
    (tmp_path / 'reorder').touch()
    assert 'other' in check(410, True)


def test_signal_refresh_retains_dns_on_full_repair_and_disable(tmp_path):
    block = HOOK[HOOK.index('refresh_telegram_call_signal_set() {'):HOOK.index('reset_iptables_chain() {')]
    cleanup = HOOK[HOOK.index('cleanup_telegram_call_learning_rules() {'):HOOK.index('telegram_call_active_protocols() {')]
    # Stateful double: an ipset flush/destroy really removes the DNS host.
    out = run(tmp_path, r"""
TELEGRAM_CALL_SIGNAL_SET=static
for name in static shadowsocks vmess vless vless2 trojan hysteria2; do
    echo 192.0.2.99 > "$name"
done
telegram_call_signal_set() { echo "$1"; }
telegram_call_telegram_route_enabled() { [ "$1" = "$owner" ]; }
telegram_call_all_signal_sets() { echo 'static shadowsocks vmess vless vless2 trojan hysteria2'; }
telegram_call_all_client_sets() { :; }
remove_iptables_chain() { :; }
ipset() {
    case "$1" in
        save) for name in static shadowsocks vmess vless vless2 trojan hysteria2; do
                  echo "create $name hash:net family inet"
                  while read -r ip; do echo "add $name $ip"; done < "$name"
              done ;;
        flush|destroy) [ ! -f "$2" ] || : > "$2" ;;
        create) : ;;
        add) if [ "$fail" = 1 ]; then return 1; fi
             grep -Fxq "$3" "$2" || echo "$3" >> "$2" ;;
        del) grep -Fxv "$3" "$2" > next; mv next "$2" ;;
        *) return 1 ;;
    esac
}
""" + block + cleanup + r"""
for owner in vless vless vless2; do
    refresh_telegram_call_signal_set || exit 2
    for name in shadowsocks vmess vless vless2 trojan hysteria2; do
        grep -Fxq 192.0.2.99 "$name" || echo lost
    done
done
grep -c '/' vless || :
grep -c '/' vless2
cleanup_telegram_call_learning_rules
grep -Fxq 192.0.2.99 vless2 || echo lost
owner=vless
fail=1
if refresh_telegram_call_signal_set; then echo false_success; fi
echo done
""")
    assert out == ['0', '3', 'done']

def test_streaming_fallback_ignores_refresh_clock_and_sees_real_edits(tmp_path):
    a = dump({'unblockvless': ['198.51.100.1'], 'unblockvless2': ['198.51.100.2']})
    (tmp_path / 'a').write_text(a)
    (tmp_path / 'b').write_text(a.replace('198.51.100.2', '198.51.100.1'))
    result = run(tmp_path, sched() + """
dedupe_locked=1
BYPASS_RUNTIME_DEDUPE_INPUT_CACHE=0
status_updated_at() { echo "$clock"; }
data=a
for clock in 1000 1060 1120 1180 1240 1300 2200; do
    case "$clock" in 1120) data=b;; 1180) cfg=other;; 1240) rc=1;; 1300) rc=0;; esac
    if runtime_dedupe_due; then echo "$clock"; mark_runtime_dedupe_done; fi
done
""")
    assert result == ['1000', '1120', '1180', '2200']
    assert not (tmp_path / 'state.input').exists()


def test_candidate_filter_preserves_reports_and_priority(monkeypatch):
    rng = random.Random(1119)
    select = routes._runtime_candidates
    for i in range(24):
        data = {k: set() for k in SETS}
        for name in ('unblockvless', 'unblockvless2', 'unblocktroj', 'unblockvlessudp'):
            data[name].update('192.0.2.' + str(j) for j in rng.sample(range(1, 255), 70))
        data['unblockvless6'].update(('2001:db8::1', '2001:db8::2'))
        data['unblockvless2v6'].add('2001:db8::/120')
        data['unblockvlesspriority'].add('192.0.2.0/26')
        data['unblockvless2'].add('192.0.2.128/27')
        data['unblockvless'].add('198.51.100.10')
        filtered = select(data)
        assert '198.51.100.10' not in filtered['unblockvless']
        assert filtered['unblockvless6'] == data['unblockvless6']
        assert filtered['unblockvlesspriority'] == data['unblockvlesspriority']
        def read(*args, **kwargs):
            return SimpleNamespace(returncode=0, stdout=dump(data))
        with monkeypatch.context() as ctx:
            ctx.setattr(routes, '_runtime_candidates', lambda x: x)
            expected = routes.analyze_runtime_route_intersections(run_command=read, strict=True)
        assert routes.analyze_runtime_route_intersections(run_command=read, strict=True) == expected
    data['unblockvless'].add('not-an-address')
    assert select(data) is data


def test_quic_probe_index_is_only_a_negative_filter(tmp_path):
    body = HOOK[HOOK.index('quic_redirect_ports()'):HOOK.index('telegram_call_route_enabled()')]
    job = body.replace('iptables-save', 'dump') + """
dump() { cat rules; return "$rc"; }
refresh_udp_quic_reject_port() { :; }
ipset() { :; }
iptables() { case " $* " in *" -C "*) echo probe; return 1 ;; esac; }
UDP_QUIC_REJECT_PORT=10944
refresh_udp_quic_block_rules
"""
    rules = ('*nat\n:PREROUTING ACCEPT [0:0]\n'
             '-A PREROUTING -p udp -m set --match-set unblockvlessudp dst '
             '-j REDIRECT --to-ports 10812\nCOMMIT\n')
    (tmp_path / 'rules').write_text(rules)
    assert run(tmp_path, 'rc=0\n' + job) == ['probe']
    assert len(run(tmp_path, 'rc=1\n' + job)) == 42
    (tmp_path / 'rules').write_text(rules.replace('COMMIT', ''))
    assert len(run(tmp_path, 'rc=0\n' + job)) == 42


def test_priority_refresh_writes_delta_only_and_rechecks(tmp_path):
    body = SCHED[SCHED.index('domain_in_list()'):SCHED.index('remove_runtime_overlap_from_set()')]
    job = body + r"""
RUNTIME_DEDUPE_LOCK_DIR=private
UNBLOCK_DIR=.
VLESS_PRIORITY_DOMAINS="one.test two.test one.test"
YOUTUBE_ROUTE_PRIORITY_DOMAINS="two.test"
LOCAL_RE='^127[.]'
mkdir -p private
echo one.test >vless.txt
echo two.test >vless-2.txt
priority_refresh_signature() { if [ -f edit ]; then echo changed; else echo stable; fi; }
youtube_route_protocol() { echo vless2; }
dig() {
    echo request >>calls
    if [ -f race ]; then touch edit; fi
    if [ -f offline ]; then return 1; fi
    if [ "$5" = one.test ] && [ -f incomplete ]; then
        case "$(cat incomplete)" in
            empty) return 0 ;;
            timeout) return 1 ;;
            failed) echo ';; ->>HEADER<<- opcode: QUERY, status: SERVFAIL, id: 1' ;;
            truncated) echo ';; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1' ;;
        esac
        echo ';; flags: qr rd ra; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 0'
        return 0
    fi
    echo ';; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1'
    echo ';; flags: qr rd ra; QUERY: 1, ANSWER: 3, AUTHORITY: 0, ADDITIONAL: 0'
    echo 'one.test. 1 IN A 127.0.0.1'
    echo 'one.test. 1 IN CNAME alias.example.'
    echo 'alias.example. 1 IN A 192.0.2.42'
}
ipset() {
    case "$1" in
        list) return 1 ;;
        create) return 0 ;;
        save)
            for name in unblockvless unblockvless2 unblockvlesspriority unblockvless2priority; do
                echo "create $name hash:net"
            done
            if [ -f applied ]; then
                echo "add unblockvless 192.0.2.42"
                echo "add unblockvlesspriority 192.0.2.42"
            else
                echo "add unblockvless2priority 192.0.2.42"
                echo "add unblockvless2 192.0.2.42"
            fi ;;
        restore) cat >>ops; [ ! -f failed ] || return 1; touch applied ;;
        *) exit 5 ;;
    esac
}
apply_vless_priority_domain_ips && echo success
"""
    (tmp_path / 'offline').touch()
    assert run(tmp_path, job + '\ntrue') == []
    assert not (tmp_path / 'ops').exists()
    (tmp_path / 'offline').unlink()
    for mode in ('empty', 'timeout', 'failed', 'truncated'):
        (tmp_path / 'incomplete').write_text(mode)
        assert run(tmp_path, job + '\ntrue') == []
        assert not (tmp_path / 'ops').exists()
    (tmp_path / 'incomplete').unlink()
    assert run(tmp_path, 'touch race\n' + job + '\ntrue') == []
    assert not (tmp_path / 'ops').exists()
    (tmp_path / 'race').unlink()
    assert run(tmp_path, 'touch failed\n' + job + '\ntrue') == []
    (tmp_path / 'failed').unlink()
    (tmp_path / 'ops').unlink()
    (tmp_path / 'calls').unlink()
    assert run(tmp_path, job) == ['success']
    assert len((tmp_path / 'calls').read_text().splitlines()) == 2
    assert run(tmp_path, job) == ['success']
    assert sorted((tmp_path / 'ops').read_text().splitlines()) == sorted([
        f'{op} {name} 192.0.2.42' for op, name in (
            ('add', 'unblockvless'), ('add', 'unblockvlesspriority'),
            ('del', 'unblockvless2'), ('del', 'unblockvless2priority'))])

    # A full batch must obey the same completeness check without
    # repeating DNS lookups. Neither stale nor truncated input can commit.
    (tmp_path / 'calls').unlink()
    (tmp_path / 'ops').unlink()
    offline_job = 'priority_batch=results\n' + job
    replies = tmp_path / 'results'
    for answer in ('', 'two.test A 192.0.2.99 #2\n', 'two.test A #0\ntwo.test A #0\n'):
        replies.write_text('one.test A 192.0.2.42 #1\n' + answer)
        assert run(tmp_path, offline_job + '\ntrue') == []
    replies.write_text('one.test A 192.0.2.42 #1\ntwo.test A #0\n')
    assert run(tmp_path, offline_job) == ['success']
    assert not (tmp_path / 'calls').exists() and not (tmp_path / 'ops').exists()


def test_nat_repair_exact_mutations_all_slots(tmp_path):
    """Exercise the actual planner. Replay only a constrained synthetic vocabulary."""
    block = HOOK[HOOK.index('protocol_redirect_plan()'):HOOK.index('refresh_protocol_redirects()')]
    block = block.replace('iptables-save', 'snapshot')
    push = '-A PREROUTING -p tcp -m tcp --dport 5223 -j RETURN'
    other = '-A PREROUTING -i br1 -p tcp -m set --match-set unblocktroj dst -j REDIRECT --to-ports 9876'
    start = '*nat\n:PREROUTING ACCEPT [0:0]\n' + push + '\n'
    ports = dict(vlesspriority=10812, vless2priority=10814, vless=10812,
                 vless2=10814, hy2=10841, troj=10829, vmess=10815, sh=1082)

    def rule(proto, name, port):
        return f'-A PREROUTING -p {proto} -m set --match-set {name} dst -j REDIRECT --to-ports {port}'

    def expected(owner='vless2', second=True, hy=True):
        tcp = ['vless2', 'vless'] if owner == 'vless2' else ['vless', 'vless2']
        names = ['vlesspriority', 'vless2priority', *tcp, 'hy2', 'vless2', 'vless', 'troj', 'vmess', 'sh']
        return [rule(proto, 'unblock' + name, ports[name])
                for i, name in enumerate(names)
                if (second or not name.startswith('vless2')) and (hy or name != 'hy2')
                for proto in (['tcp'] if i in (2, 3) else ['udp'] if i in (5, 6) else ['udp', 'tcp'])]

    good = expected()
    cases = [(good, 0), ([], 16), (good[::-1], 30)]
    for i, line in enumerate(good):
        cases.extend([(good[:i] + good[i+1:], 1),
                      (good[:i] + [line] + good[i:], 1),
                      (good[:i] + [line.rsplit(' ', 1)[0] + ' 4567'] + good[i+1:], 2),
                      (good[:i] + good[i+1:] + [line], 2 if i+1 < len(good) else 0)])
    for slot in ports:
        cases.append(([x for x in good if f' unblock{slot} dst ' not in x], 2))
    job = block + '\nsnapshot() { cat "$file"; }\n'
    variants = [('vless2', True, True)] * len(cases)
    for owner, second, hy in [('vless', True, True), ('vless', False, True), ('vless2', True, False)]:
        variants.append((owner, second, hy))
        cases.append((good, 2 if second else 4))
    for i, ((initial, _), (owner, second, hy)) in enumerate(zip(cases, variants)):
        (tmp_path / f's{i}').write_text(start + '\n'.join([*initial, other, 'COMMIT', '']))
        job += (f'file=s{i}; vless2_key_path={"ok" if second else ""}; '
                f'hysteria2_key_path={"ok" if hy else ""}; echo ==; protocol_redirect_plan {owner} || exit 3\n')
    output = run(tmp_path, job)
    for (initial, changes), variant in zip(cases, variants):
        assert output.pop(0) == '=='
        actual = [push, *initial, other]
        for _ in range(changes):
            op, position, proto, name, port = output.pop(0).split()
            if op == 'D':
                actual.remove(rule(proto, name, port))
            else:
                assert op == 'I'
                actual.insert(int(position)-1, rule(proto, name, port))
        assert [x for x in actual if x not in (push, other)] == expected(*variant)
        assert [x for x in actual if x in (push, other)] == [push, other]
    assert not output


def test_nat_repair_requires_complete_snapshot_and_postimage(tmp_path):
    block = HOOK[HOOK.index('protocol_redirect_plan()'):HOOK.index('refresh_protocol_redirects()')]
    block = block.replace('iptables-save', 'snapshot')
    source = block + r"""
snapshot() { cat rules; return "$rc"; }
iptables() { echo write; return "$fail"; }
for rc in 1 0; do
    for fail in 1 0; do
        reconcile_protocol_redirects vless && exit 4
        echo rejected
    done
done
"""
    start = '*nat\n:PREROUTING ACCEPT [0:0]\n'
    for bad in (start, start + 'bad\nCOMMIT\n', start + 'COMMIT\nCOMMIT\n'):
        (tmp_path / 'rules').write_text(bad)
        assert run(tmp_path, source) == ['rejected'] * 4
    (tmp_path / 'rules').write_text(start + 'COMMIT\n')
    assert run(tmp_path, source) == ['rejected'] * 2 + ['write', 'rejected'] + ['write'] * 10 + ['rejected']


def test_priority_marker_requires_same_owner_and_monotonic_interval(tmp_path):
    src = SCHED[SCHED.index('priority_refresh_due()'):SCHED.index('runtime_dedupe_due()')]
    run(tmp_path, src + r"""
PRIORITY_REFRESH_STATE_FILE=stamp
PRIORITY_REFRESH_INTERVAL_SECONDS=900
clock=1000
owner=a
date() { echo "$clock"; }
priority_refresh_signature() { echo "$owner"; }
priority_refresh_due || exit 2
owner=b
if mark_priority_refresh_done || [ -e stamp ]; then exit 3; fi
priority_refresh_due && mark_priority_refresh_done || exit 4
clock=1899
if priority_refresh_due; then exit 5; fi
clock=1900
priority_refresh_due || exit 6
clock=999
priority_refresh_due || exit 7
""")


def test_overlap_probes_only_possible_winners_and_verifies_live_membership(tmp_path):
    block = SCHED[SCHED.index('remove_runtime_overlap_from_set()'):SCHED.index('portable_stream_signature()')]
    rows = ['create unblockvlesspriority hash:net',
            'create unblockvless2 hash:net', 'create unblockvless2udp hash:net',
            'add unblockvless2 192.0.2.128/26',
            'add unblockvless2 192.0.2.66', 'add unblockvless2udp 192.0.2.45']
    rows.extend(f'add unblockvlesspriority 192.0.2.{i}' for i in range(1, 255))
    (tmp_path / 'fixture').write_text('\n'.join(rows) + '\n')
    job = block + r"""
RUNTIME_DEDUPE_LOCK_DIR=.
priority_expected=same
priority_refresh_signature() { echo "$owner"; }
youtube_route_protocol() { echo vless2; }
ipset() {
    case "$1" in
        save) cat fixture; return "$rc" ;;
        test) echo probe "$2" "$3" >> actions; [ "$3" != 192.0.2.66 ] ;;
        del) echo delete "$2" "$3" >> actions; return "$fail" ;;
        *) exit 22 ;;
    esac
}
: >actions
if dedupe_vless_priority_overlaps; then echo ok; else echo failed; fi
cat actions
"""
    for env in ('rc=1 fail=0 owner=same', 'rc=0 fail=0 owner=edited'):
        assert run(tmp_path, env + '\n' + job) == ['failed']
    assert run(tmp_path, 'rc=0 fail=1 owner=same\n' + job)[0] == 'failed'
    result = run(tmp_path, 'rc=0 fail=0 owner=same\n' + job)
    assert result[0] == 'ok'
    probes = [line.split()[2] for line in result if line.startswith('probe ')]
    removed = [line.split()[2] for line in result if line.startswith('delete ')]
    assert len(probes) == 66 and set(probes) == {f'192.0.2.{i}' for i in [45, 66, *range(128, 192)]}
    assert set(removed) == set(probes) - {'192.0.2.66'}


def test_overlap_filter_matches_all_ipv4_prefix_lengths_on_minimal_awk(tmp_path):
    import ipaddress
    block = SCHED[SCHED.index('remove_runtime_overlap_from_set()'):SCHED.index('dedupe_vless_priority_overlaps()')]
    # Compare the actual filter with an independent bit-mask implementation.
    addresses = ['0.0.0.0', '127.255.255.255', '128.0.0.0', '198.51.100.167', '255.255.255.255']
    nets = [ipaddress.ip_network(f'198.51.100.167/{bits}', strict=False) for bits in range(33)]
    for net in nets:
        addresses.extend(map(str, [net.network_address, net.broadcast_address]))
        for bound in (int(net.network_address)-1, int(net.broadcast_address)+1):
            if 0 <= bound < 2**32:
                addresses.append(str(ipaddress.ip_address(bound)))
    addresses = sorted(set(addresses))
    names = [f'w{i}' for i in range(len(nets))]
    rows = ['create loser hash:net', *(f'add loser {ip}' for ip in addresses)]
    for name, net in zip(names, nets):
        rows.extend([f'create {name} hash:net', f'add {name} {net}'])
    (tmp_path / 'sets').write_bytes(('\n'.join(rows) + '\n').encode())
    job = block + '\nscan=sets\npairs=result\nremove_runtime_overlap_from_set loser "' + ' '.join(names) + '" || exit 1\ncat result\n'
    assert sorted(run(tmp_path, job)) == sorted(
        f'loser {name} {ip}' for name, net in zip(names, nets) for ip in addresses if ipaddress.ip_address(ip) in net)


def test_only_confirmed_names_shortcut_ipset_during_detached_repair(tmp_path):
    block = HOOK[HOOK.index('call_set_exists()'):HOOK.index('remove_telegram_call_prerouting_jumps()')]
    assert run(tmp_path, block + r"""
ipset() { echo "$2" >>calls; return 1; }
repair_sets="
unblockvless2
unblockvlesspriority
"
mangle_only=1
call_set_exists unblockvless2 || exit 4
if call_set_exists unblockvless; then exit 5; fi
mangle_only=0
if call_set_exists unblockvless2; then exit 6; fi
cat calls
""") == ['unblockvless', 'unblockvless2']


def test_live_pair_prefilter_matches_full_path(monkeypatch):
    rng = random.Random(1122)
    padding = {f'198.19.0.{i}' for i in range(1, 130)}
    sample = ['0.0.0.0/0', '198.19.0.1/29', '198.19.0.1/32', '198.19.0.96/28',
              '198.19.0.254', '198.19.0.1', '198.19.0.10', '198.19.0.127/26']
    extra = ['2001:db8::1', '2001:db8::/32', 'bad', '198.19.0.1/255.255.255.0']
    for i in range(120):
        values = sample + extra if i % 3 == 0 else sample
        left = padding | set(rng.sample(values, 5))
        right = set(rng.sample(values, 4))
        args = dict(loser_priority_members=rng.sample(values, 2),
                    winner_priority_members=rng.sample(values, 2))
        f = service_routes._runtime_overlapping_loser_members
        actual = f(left, right, **args)
        with monkeypatch.context() as patch:
            patch.setattr(service_routes, '_ipv4_pair_candidates', lambda a, b: (a, b))
            assert actual == f(left, right, **args)


def test_host_only_pair_matches_full_path_including_priorities(monkeypatch):
    left = {f'192.0.2.{i}' for i in range(1, 180)}
    other = {f'198.51.100.{i}' for i in range(1, 180)}
    both = {'192.0.2.1', '192.0.2.4', '192.0.2.50'}
    assert service_routes._ipv4_pair_candidates(left, other | both) == (both, both)
    check = service_routes._runtime_overlapping_loser_members
    for extra in (set(), both, {'192.0.2.0/29'}, {'192.0.2.1/32'}, {'2001:db8::1'}, {'invalid'}):
        for a, b in ((set(), set()), (both, set()), (both, both), (set(), {'192.0.2.0/27'})):
            priorities = dict(loser_priority_members=a, winner_priority_members=b)
            actual = check(left, other | extra, **priorities)
            with monkeypatch.context() as patch:
                patch.setattr(service_routes, '_ipv4_pair_candidates', lambda x, y: (x, y))
                assert actual == check(left, other | extra, **priorities)


def test_member_fast_path_checks_every_live_header():
    text = 'create a hash:net\ncreate b hash:net\nadd a 192.0.2.1 timeout 120\n'

    def parse(raw):
        return routes.read_runtime_ipset_members_map(
            ['a', 'b'], strict=True, run_command=lambda *a, **k: SimpleNamespace(stdout=raw, returncode=0))

    assert parse(text) == {'a': {'192.0.2.1'}, 'b': set()}
    for raw in ('add a 192.0.2.1\n' + text, text + 'create a hash:net\n',
                text + 'add unknown 192.0.2.1\n', text + 'add a\n', text + 'flush a 123\n',
                text.replace('create b hash:net\n', '')):
        with pytest.raises(RuntimeError):
            parse(raw)


@pytest.mark.parametrize('fault', ['none', 'partial', 'concurrent', 'invalid'])
def test_verified_batch_deletes_only_exact_pair(monkeypatch, fault):
    members = ['192.0.2.1', '192.0.2.2']
    prefix = 'create unblockvless hash:net\n'
    before = prefix + ''.join('add unblockvless ' + ip + '\n' for ip in members)
    snapshots = iter([before, before if fault == 'concurrent' else prefix])
    writes = []

    def command(args, **kw):
        if args == ['ipset', 'save']:
            return SimpleNamespace(returncode=0, stdout=next(snapshots))
        assert args == ['ipset', 'restore']
        writes.append(kw['input'])
        return SimpleNamespace(returncode=int(fault == 'partial'))

    def cleanup(*, strict, run_command, delete_batch, read_members):
        run_command(['ipset', 'save'])
        targets = ['192.0.2.1\nflush', members[1]] if fault == 'invalid' else members
        ok = delete_batch('unblockvless', targets)
        return {'deleted_members': 2 if ok else 0, 'failed_members': 0 if ok else 2}

    monkeypatch.setattr(service_routes, 'cleanup_runtime_service_route_intersections', cleanup)
    _, snapshot = service_routes.verified_runtime_cleanup(['unblockvless'], run_command=command)
    assert snapshot == (prefix if fault == 'none' else None)
    assert writes == ([] if fault == 'invalid' else ['del unblockvless 192.0.2.1\ndel unblockvless 192.0.2.2\n'])


@pytest.mark.parametrize('workers', [1, 2])
def test_priority_dns_preserves_family_order_and_rejects_partial(tmp_path, workers):
    import route_dns_batch as dns
    requests = tmp_path / 'requests'
    requests.write_text('@ unblockvless A one.test\n@ unblockvless AAAA one.test\n')
    for fail in (False, True):
        def resolve(query):
            assert query[2:] == ('127.0.0.1', 53)
            return (['192.0.2.7'], 1, True) if query[1] == 'A' else ([], 0, not fail)

        def run_batch():
            return dns.priority_answers(requests, '127.0.0.1', 53, workers, resolve=resolve)

        if fail:
            with pytest.raises(ValueError):
                run_batch()
        else:
            assert run_batch() == 'one.test A 192.0.2.7 #1\none.test AAAA #0'


@pytest.mark.skipif(sys.platform != 'linux', reason='requires Linux /proc and flock')
def test_abandoned_lock_owner_and_legacy_priority(tmp_path, monkeypatch):
    import os
    import route_lock
    lock = tmp_path / 'lock'
    priority = lock / 'priority'
    priority.mkdir(parents=True)
    (priority / 'answers').touch()
    (priority / 'owners').touch()
    now = int(time.time())
    monkeypatch.setattr(route_lock.time, 'time', lambda: now)
    for age in (119, 120):
        os.utime(lock, (now - age, now - age))
        assert route_lock.recover(lock, 'dedupe', 120) == (age == 120)
    assert not lock.exists()
    lock.mkdir()
    (lock / 'pid').write_text(str(os.getpid()))
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    token = f'{os.getpid()} {route_lock.identity(os.getpid())} {boot} 0'
    (lock / 'owner').write_text(token)
    assert not route_lock.recover(lock, 'ipset', 0)
    # A reused PID is not the recorded process. Preserve unknown objects.
    (lock / 'owner').write_text(f'{os.getpid()} 0 {boot} 0')
    (lock / 'foreign').touch()
    with pytest.raises(ValueError):
        route_lock.recover(lock, 'ipset', 0)
    (lock / 'foreign').unlink()
    (lock / 'generation').symlink_to(lock / 'pid')
    with pytest.raises(ValueError):
        route_lock.recover(lock, 'ipset', 0)
    (lock / 'generation').unlink()
    assert route_lock.recover(lock, 'ipset', 0)
    assert not lock.exists()


@pytest.mark.skipif(not shutil.which('busybox') or sys.platform != 'linux', reason='BusyBox /proc lifecycle')
def test_cron_preserves_scheduler_and_dns_child(tmp_path):
    import os
    # Run the actual entrypoint. No network, host ipsets or system paths.
    f = tmp_path / 'S99unblock'
    source = SCHED.replace('#!/bin/sh', '#!' + shutil.which('busybox') + ' ash', 1)
    before, dispatch = source.split('trap cleanup_session EXIT', 1)
    f.write_text(before + r"""
run_refresh_if_check_due() { :; }
run_youtube_edge_cdn_quality_if_due() { :; }
run_youtube_edge_prefetch_if_due() { :; }
unblock_ipset_running() { return 1; }
priority_refresh_due() { return 0; }
prepare_priority_dns() (
    touch resolving
    while [ ! -f finish ]; do sleep 0.05; done
    touch resolved
)
apply_vless_priority_domain_ips_if_due() { test -f resolved && touch applied; }
runtime_dedupe_due() { test -f applied && touch complete; return 1; }
trap cleanup_session EXIT""" + dispatch)
    f.chmod(0o700)
    env = dict(os.environ, BYPASS_UNBLOCK_REFRESH_PID_FILE=str(tmp_path / 'pid'),
               REDIRECT_LOCK_DIR=str(tmp_path / 'redirect'),
               BOT_DIR=str(APP), BYPASS_RUNTIME_DEDUPE_LOCK_DIR=str(tmp_path / 'writer'))
    opts = dict(cwd=tmp_path, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait_file(name):
        for _ in range(120):
            if (tmp_path / name).is_file():
                return
            time.sleep(.05)
        pytest.fail('missing ' + name)

    starts = [subprocess.Popen([f, 'start'], **opts) for _ in range(2)]
    try:
        assert [p.wait(timeout=8) for p in starts] == [0, 0]
        wait_file('resolving')
        pid = (tmp_path / 'pid').read_text()
        assert not (tmp_path / 'writer').exists()
        subprocess.run([f, 'tick'], check=True, timeout=5, **opts)
        assert (tmp_path / 'pid').read_text() == pid
        assert not (tmp_path / 'complete').exists()
        (tmp_path / 'finish').touch()
        wait_file('complete')
    finally:
        (tmp_path / 'finish').touch()
        subprocess.run([f, 'stop'], check=True, timeout=10, **opts)
    assert not (tmp_path / 'writer').exists()
    assert not (tmp_path / 'pid').exists()


def test_call_cleanup_index_never_supplies_rule_arguments(tmp_path):
    block = HOOK[HOOK.index('call_jump_candidates()'):HOOK.index('remove_telegram_call_prerouting_jumps()')]
    block = block.replace('iptables-save', 'dump')
    fixture = block + r"""
dump() { cat rules; return "$rc"; }
for rc in 0 1; do
    jump_read=0
    if jump_names=$(call_jump_candidates nat CALL); then jump_read=1; fi
    echo "$jump_read"
    for item in a ab abc other; do
        if call_jump_possible "$item"; then echo "$item"; fi
    done
done
"""
    head = '*nat\n:PREROUTING ACCEPT [0:0]\n'
    body = ('-A PREROUTING -p udp -m set --match-set ab dst -j CALL\n'
            '-A PREROUTING -p udp -m set --match-set abc dst -j RETURN\n'
            '-A PREROUTING -p udp -m set --match-set other dst -j ACCEPT\n')
    rules = tmp_path / 'rules'
    rules.write_text(head + body + 'COMMIT\n')
    fallback = ['0', 'a', 'ab', 'abc', 'other']
    assert run(tmp_path, fixture) == ['1', 'ab', 'abc'] + fallback
    for bad in (head + body, head + 'COMMIT\nCOMMIT\n', head + 'oops\nCOMMIT\n',
                head + body.replace('--match-set', '--set') + 'COMMIT\n',
                head + body.replace(' ab ', ' $(touch-bad) ') + 'COMMIT\n',
                head + body * 129 + 'COMMIT\n', '*nat\nCOMMIT\n'):
        rules.write_text(bad)
        assert run(tmp_path, fixture) == fallback * 2


def test_call_cleanup_only_deletes_matching_live_jumps(tmp_path):
    block = HOOK[HOOK.index('call_jump_candidates()'):HOOK.index('remove_iptables_chain()')]
    block = block.replace('iptables-save', 'dump')
    fixture = block + r"""
table_name=mangle
chain_name=PROXY
TELEGRAM_CALL_LEARN_CHAIN=LEARN
TELEGRAM_CALL_TPROXY_CHAIN=PROXY
telegram_call_all_client_sets() { echo absent; }
telegram_call_all_signal_sets() { echo signal; }
telegram_call_client_udp_cleanup_ports() { echo 443; }
call_set_exists() { return 0; }
dump() { cat rules; }
left=2
iptables() {
    case "$*" in
        *" --match-set signal dst -j PROXY") [ "$left" -gt 0 ] ;;
        *" --match-set stale "*) echo unexpected; return 1 ;;
        *) return 1 ;;
    esac
}
delete_redirect_rule() {
    echo "$*"
    left=$((left-1))
    test "$left" -ge 0
}
remove_telegram_call_prerouting_jumps
echo "$left"
"""
    (tmp_path / 'rules').write_text(
        '*mangle\n:PREROUTING ACCEPT [0:0]\n'
        '-A PREROUTING -p udp -m set --match-set signal dst -j PROXY\n'
        '-A PREROUTING -p udp -m set --match-set stale dst -j PROXY\nCOMMIT\n')
    expected = '-t mangle -D PREROUTING -p udp -m set --match-set signal dst -j PROXY'
    assert run(tmp_path, fixture) == [expected, expected, '0']


def test_refresh_check_fallback_and_due_boundaries(tmp_path):
    source = SCHED.split('\ncase "$1" in\n', 1)[0].replace('/opt/bin/unblock_ipset.sh', './refresh')
    out = run(tmp_path, source + r"""
UNBLOCK_DIR=.
REFRESH_STATE_FILE=ref
STATUS_FILE=status
LOG_FILE=log
UNBLOCK_IPSET_LOCK_DIR=runtime
clock=1001
TEST_BACKEND=dnsmasq
date() { echo "$clock"; }
detect_dns_backend() { echo "$TEST_BACKEND"; }
stat() { echo invoked >>stats; return 1; }
echo '{"status":"success", "updated_at":1000}' >status
for n in shadowsocks vmess vless vless-2 trojan hysteria2; do
    echo alpha > "$n.txt"
done
printf '#!/bin/sh\necho yes >> work\n' >refresh
chmod +x refresh
mark_refresh_state
clock=4599; run_refresh_if_due
test ! -e work && test ! -e log || exit 1
clock=4600; run_refresh_if_due
test ! -e work && test ! -e log || exit 2
clock=4601; run_refresh_if_due
clock=22600; run_refresh_if_due
test ! -e work || exit 3
test "$(wc -l < log)" -eq 1 || exit 4
test "$(refresh_state_updated_at)" = 1001 || exit 5
clock=22601; run_refresh_if_due
test "$(wc -l < work)" -eq 1 || exit 6
test "$(refresh_state_updated_at)" = 22601 || exit 7
clock=22602
echo omega >vless.txt
run_refresh_if_due
test "$(wc -l < work)" -eq 2 || exit 8
rm -f vless-2.txt
run_refresh_if_due
test "$(wc -l < work)" -eq 3 || exit 9
run_refresh_if_due
test "$(wc -l < work)" -eq 3 || exit 10
echo alpha > vless-2.txt
run_refresh_if_due
test "$(wc -l < work)" -eq 4 || exit 11
TEST_BACKEND=ndnproxy
run_refresh_if_due
test "$(wc -l < work)" -eq 5 || exit 12
run_refresh force
test "$(wc -l < work)" -eq 6 || exit 13
test ! -e stats || exit 14
(sha256sum() { command sha256sum "$1"; }
 if refresh_current_signature; then exit 1; fi) || exit 17
route_content_signature() { echo incomplete; }
if refresh_current_signature; then exit 15; fi
route_content_signature() { return 1; }
if refresh_current_signature; then exit 16; fi
echo ok
""")
    assert out == ['ok']


def test_failed_ipv6_work_cannot_be_confirmed(tmp_path):
    body = HOOK[HOOK.index('install_ipv6_fallback_rules()'):HOOK.index('# shellcheck disable=SC2154')]
    assert run(tmp_path, body + r"""
ipset() { [ "$2" = unblocksh6 ]; }
ip6tables() {
    case "$1:$mode" in
        -C:busy) return 0 ;;
        -C:*) return 1 ;;
        -I:drop) case "$*" in *DROP) return 0 ;; esac ;;
    esac
    return 1
}
BYPASS_IPV6_FALLBACK_ENABLED=1
for mode in busy fail drop; do
    redirect_failed=0
    redirect_deletes=0
    install_ipv6_fallback_rules
    echo "$mode $redirect_failed $redirect_deletes"
done
""") == ['busy 1 4', 'fail 1 0', 'drop 0 0']


def test_reset_requires_ordered_exact_kernel_postimage(tmp_path):
    source = HOOK[HOOK.index('mangle_write() {'):HOOK.index('# Only skip a short burst')]
    out = run(tmp_path, source + r"""
TELEGRAM_CALL_LEARN_CHAIN=L
TELEGRAM_CALL_TPROXY_CHAIN=P
requested=
check_reset=1
iptables() { return 0; }
mangle_write -I PREROUTING -p tcp -j L
mangle_write -I PREROUTING 1 -p udp -j P
mangle_write -I PREROUTING 1 -w -p udp -d 192.0.2.10 --dport 3478 -j TPROXY --on-port 11812 --tproxy-mark 0x71/0x71
mangle_write -A L -d 192.0.2.0/24 -j RETURN
mangle_write -A P -p udp -j TPROXY --on-port 11812 --tproxy-mark 0x71/0xffffffff
before='*mangle
:PREROUTING ACCEPT
:OUTPUT ACCEPT
-A OUTPUT -j ACCEPT
COMMIT'
digest=$(printf '%s\n' "$before" | sha256sum)
redirect_before="policy:members:${digest%% *}:reset"
actual='*mangle
:PREROUTING ACCEPT
:OUTPUT ACCEPT
:L -
:P -
-A PREROUTING -d 192.0.2.10/32 -p udp -m udp --dport 3478 -j TPROXY --on-port 11812 --on-ip 0.0.0.0 --tproxy-mark 0x71/0x71
-A PREROUTING -p udp -j P
-A PREROUTING -p tcp -j L
-A OUTPUT -j ACCEPT
-A L -d 192.0.2.0/24 -j RETURN
-A P -p udp -j TPROXY --on-port 11812 --on-ip 0.0.0.0 --tproxy-mark 0x71/0xffffffff
COMMIT'
mangle="$actual"
check_mangle_reset || exit 1
for fault in 's/11812/11814/' '/^-A L/d' '/^-A P -p/d' '/^:P/d' '/^-A L/p' \
             's/OUTPUT -j ACCEPT/OUTPUT -j DROP/' '/^COMMIT/d' '/^-A PREROUTING/{N;s/\(.*\)\n\(.*\)/\2\n\1/;}'; do
    mangle=$(printf '%s\n' "$actual" | sed "$fault")
    if check_mangle_reset; then exit 2; fi
done
iptables() { return 1; }
if mangle_write -A L -j RETURN; then exit 3; fi
test "$redirect_failed" = 1 || exit 4
echo ok
""")
    assert out == ['ok']


def test_youtube_cleanup_checks_current_hosts_subnets_and_mutations(monkeypatch):
    import youtube_edge_prefetch_runner as runner
    current = ['192.0.2.0/25', '192.0.2.11', '192.0.2.129', '192.0.2.128/26',
               '2001:db8::/64', 'broken', '198.51.100.7']
    def command(args, **kwargs):
        assert args[0] == 'ipset' and args[2] == 'fixture'
        if args[1] == 'list':
            return SimpleNamespace(returncode=0, stdout='Members:\n' + '\n'.join(current))
        assert args[1] == 'del'
        current.remove(args[3])
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(runner, '_run_command', command)
    assert runner.ipset_delete_overlaps('fixture', '192.0.2.0/25') == 2
    assert runner.ipset_delete_overlaps('fixture', '192.0.2.11') == 0
    current.append('192.0.2.11/32')
    assert runner.ipset_delete_overlaps('fixture', '192.0.2.11') == 1
    assert runner.ipset_delete_overlaps('fixture', '192.0.2.191') == 1
    assert current == ['192.0.2.129', '2001:db8::/64', 'broken', '198.51.100.7']


def test_reset_with_new_sets_requires_exact_postimage(tmp_path):
    pre = HOOK[HOOK.index("sets_reset=0"):HOOK.index("# Keep the existing exact prior-layout")]
    start = HOOK.index('if [ "$redirect_failed" = 0 ] && [ -n "$redirect_before" ] &&')
    post = HOOK[start:HOOK.index('if [ "$proxy_action" = resume ]', start)]
    (tmp_path / 'pending').mkdir()
    source = """
redirect_failed=0
redirect_pending=pending
BYPASS_TELEGRAM_CALL_LEARNING_ENABLED=1
BYPASS_TELEGRAM_CALL_TPROXY_ENABLED=1
redirect_commit() { echo "stored $1"; }
redirect_signature() { [ "$check_reset" = 1 ] && [ "$mode" != fail ] && echo "$result"; }
probe() (
    age=$1 check_reset=0 mode=$4
    last_digest=r3.files.net.old.v4.v6:old:layout:ready
    redirect_before=r3.files.net.new.$2.v6:now:empty:reset
    result="r3.files.net.new.$2.v6:$3"
    """ + pre + post + """
    exit 0
)
probe 899 v4 now:layout:ready
probe 900 v4 now:layout:ready
probe 5 other now:layout:ready
probe 5 v4 changed:layout:ready
probe 5 v4 now:other:ready
probe 5 v4 now:layout:other
probe 5 v4 now:layout:ready fail
"""
    assert run(tmp_path, source) == ['stored r3.files.net.new.v4.v6:now:layout:ready']


def test_scheduler_gives_way_without_starving_or_delaying_recovery(tmp_path, monkeypatch):
    import os
    bot = (APP / 'bot.py').read_text('utf8')
    code = bot[bot.index('def _maintenance_retry_at('):bot.index('def _start_background_maintenance_thread(')]
    lock = tmp_path / 'cleanup'
    next_wake = tmp_path / 'cleanup.scheduler' / 'heartbeat'
    next_wake.parent.mkdir()
    monkeypatch.setenv('BYPASS_RUNTIME_DEDUPE_LOCK_DIR', str(lock))
    monkeypatch.setenv('REDIRECT_LOCK_DIR', str(tmp_path / 'redirect'))
    states = {}
    clock = SimpleNamespace(monotonic=lambda: now)
    env = dict(os=os, time=clock, _chatgpt_failover_states=states)
    exec(code, env)
    retry = env['_maintenance_retry_at']
    chat = 'ChatGPT / Codex auto-failover'
    now = 100
    for data in ('', '100', '99 invalid', '99 10', '100 1000'):
        next_wake.write_text(data, encoding='ascii')
        assert retry(chat, now, now, 60) is None
    for task in ('subscription auto refresh', 'UDP/QUIC drift watchdog', chat):
        for held in (lock, tmp_path / 'cleanup.dns', tmp_path / 'redirect'):
            held.mkdir()
            assert retry(task, 100, 100, 60) == 101.5
            assert retry(task, 100, 109.5, 60) == 110
            assert retry(task, 100, 110, 60) is None
            assert retry(task, 100, 130, 600) is None
            assert retry('Telegram auto-failover', 100, 100, 60) is None
            assert retry('router CPU sample', 100, 100, 5) is None
            states[1] = dict(failures=1)
            assert retry(chat, 100, 100, 60) is None
            states.clear()
            held.rmdir()
    # Stagger due times around the scheduler's 2s active window.
    if not hasattr(os, 'O_NOFOLLOW'):
        return
    next_wake.write_text('90 100', encoding='ascii')
    for offset in range(-12, 8):
        due = now = 100 + offset / 4
        for _ in range(10):
            delayed = retry(chat, due, now, 60)
            if delayed is None:
                break
            now = delayed
        else:
            pytest.fail('missed invocation')
        assert 102 <= now <= due + 10


def test_scheduler_keeps_cadence_and_does_not_hold_telegram():
    source = (APP / 'bot.py').read_text('utf8')
    worker = source[source.index('def _start_background_maintenance_thread('):
                    source.index('def _start_youtube_failover_thread(')]
    clock = SimpleNamespace(t=100)
    clock.monotonic = lambda: clock.t
    clock.thread_time = lambda: 0
    clock.is_set = lambda: clock.t >= 400
    clock.wait = lambda sec: setattr(clock, 't', clock.t + sec)
    urgent, planned = [], []

    def retry(name, due, now, interval, busy_until):
        assert busy_until == 0
        if name == 'optional' and now - due < 9:
            return now + 1.5

    tasks = [('optional', 60, 0, lambda: planned.append(clock.t)),
             ('Telegram auto-failover', 60, 0, lambda: urgent.append(clock.t))]
    env = dict(background_maintenance_thread=None, time=clock, shutdown_requested=clock,
               threading=SimpleNamespace(Thread=lambda target, **kw: SimpleNamespace(start=target)),
               _update_maintenance_active=lambda: False, _maintenance_retry_at=retry,
               _background_maintenance_tasks=lambda: tasks, BACKGROUND_TASK_SLOW_LOG_SECONDS=15)
    exec(worker, env)
    env['_start_background_maintenance_thread']()
    assert urgent == [100, 160, 220, 280, 340]
    assert planned == [109, 169, 229, 289, 349]


def test_member_only_change_requires_a_second_stable_read(tmp_path):
    start = HOOK.index('if [ "$redirect_failed" = 0 ] && [ -n "$redirect_before" ] &&')
    post = HOOK[start:HOOK.index('if [ "$proxy_action" = resume ]', start)]
    source = """
redirect_before=r3.files.net.policy.v4.v6:old:layout:ready
redirect_failed=0
check_reset=0
age=""
redirect_commit() { echo "stored $1"; }
redirect_signature() {
    if [ -f second ]; then
        [ "$next" != failed ] && echo "$next"
    else
        touch second
        echo "$changed"
    fi
}
probe() (
    rm -f second
    changed=$1 next=$2 BYPASS_REDIRECT_DYNAMIC_SETS=$3
    """ + post + """
    exit 0
)
fresh=r3.files.net.policy.v4.v6:new:layout:ready
lost=r3.files.net.policy.lost.v6:new:layout:ready
detached=r3.files.net.policy.v4.v6:new:layout:reset
probe "$fresh" "$fresh" 1
probe "$fresh" "$lost" 1
probe "$fresh" "$fresh" 0
probe "$fresh" "$redirect_before" 1
probe "$fresh" failed 1
probe "$lost" "$lost" 1
probe "$detached" "$detached" 1
"""
    assert run(tmp_path, source) == ['stored r3.files.net.policy.v4.v6:new:layout:ready']

def test_host_owner_set_and_fallback_match_baseline(tmp_path):
    import hashlib
    rng = random.Random(413)
    cases, expected = [], []
    for _ in range(20):
        groups = {'unblock'+x+y: y for x in ('vless','vless2','vmess','troj','sh','hy2')
                  for y in ('', 'udp')}
        owners = {name: {f'192.0.2.{i}' for i in rng.sample(range(1, 250), 21)}
                  for name in SETS}
        cases.append(dump(owners))
        rows = set(dump({}).splitlines()) | {'snapshot-v3 1'}
        for name, addresses in owners.items():
            rows.add('set ' + name)
            for ip in addresses:
                if name not in groups or any(
                        other != name and groups[other] == groups[name] and ip in owners[other]
                        for other in groups):
                    rows.add(name + ' ' + ip)
        expected.append(hashlib.sha256(('\n'.join(sorted(rows)) + '\n').encode()).hexdigest())
    assert signatures(tmp_path, cases) == expected
    for text, digest in zip(cases, expected):
        raw = hashlib.sha256(text.encode()).hexdigest()
        assert service_routes.verified_route_digest(text, SETS) == (raw, raw, digest)


def test_verified_networks_and_fallback(tmp_path):
    import hashlib
    cases = [dump({'unblockvless': ['192.0.2.0/' + str(prefix), '192.0.2.1'],
                   'unblockvless2': ['192.0.2.2', '192.0.3.1', '192.1.2.1'],
                   'unblocksh': ['192.0.2.0/24'], 'unblocksh6': ['2001:db8::1']})
             for prefix in range(8, 33)]
    for text, reference in zip(cases, signatures(tmp_path, cases)):
        full = text + 'create unrelated hash:ip\nadd unrelated 192.0.2.9\n'
        raw = hashlib.sha256(full.encode()).hexdigest()
        subset = hashlib.sha256((text+'create unrelated hash:ip\n').encode()).hexdigest()
        assert service_routes.verified_route_digest(full, SETS) == (raw, subset, reference)
    for member in ('192.0.2.1 timeout 50', '192.0.2.0/7', '10.00.0.1', '::1', '256.1.1.1'):
        assert service_routes.verified_route_digest(dump({'unblockvless': [member]}), SETS) is None
    for broken in (cases[0][:-1], cases[0] + cases[0], cases[0].partition('\n')[2]):
        assert service_routes.verified_route_digest(broken, SETS) is None


def test_recurring_dns_conflicts_reuse_parsing_but_never_skip_cleanup(tmp_path):
    clean = {'unblockvless': ['192.0.2.5']}
    for label, values in [('dns', ['192.0.2.5']), ('post', []), ('edit', ['192.0.2.5', '192.0.2.9'])]:
        (tmp_path / label).write_bytes(dump(dict(clean, unblockvless2=values)).encode())
    (tmp_path / 'private').mkdir()
    result = run(tmp_path, sched().replace('ulimit -f 1024', ':').replace(
        'runtime_ipset_save_signature() (', 'runtime_ipset_save_signature() (\n    echo run >> analysis'
    ) + """
dedupe_locked=1
RUNTIME_DEDUPE_LOCK_DIR=private
clock=200
data=post
runtime_dedupe_due && mark_runtime_dedupe_done || exit 1
for data in dns post dns post dns; do
    if runtime_dedupe_due; then echo worker; else echo skip; fi
done
cfg=edited
data=post
runtime_dedupe_due && echo edited
cfg=same
clock=1100
runtime_dedupe_due && echo forced
BYPASS_RUNTIME_DEDUPE_FAST=0
runtime_dedupe_due && echo policy
""")
    assert result == ['worker', 'skip', 'worker', 'skip', 'worker', 'edited', 'forced', 'policy']
    assert len((tmp_path / 'analysis').read_text().splitlines()) == 3
    assert len((tmp_path / 'state.input').read_text().splitlines()) <= 3


def test_dynamic_forwarding_requires_exact_confirmation(tmp_path):
    start = HOOK.index('if [ "$redirect_failed" = 0 ] && [ -n "$redirect_before" ] &&')
    post = HOOK[start:HOOK.index('if [ "$proxy_action" = resume ]', start)]
    script = """
redirect_failed=0
BYPASS_TELEGRAM_CALL_LEARNING_ENABLED=1
BYPASS_TELEGRAM_CALL_TPROXY_ENABLED=1
old_layout=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
last_digest=r3.files.net.sets.old.v6:prior:graph:ready
redirect_before=r3.files.net.sets.lost.v6:now:empty:reset
redirect_commit() { echo "stored $mode"; }
redirect_signature() {
    if [ "$1" = layout ]; then echo "$layout $after"; else echo "$check"; fi
}
probe() (
    age=40 mode=$1 layout=$old_layout
    after=r3.files.net.sets.new.v6:now:graph:ready
    case "$mode" in
        expired) age=900 ;;
        expired_ready) age=900; redirect_before=r3.files.net.sets.lost.v6:now:graph:ready ;;
        expired_wrong) age=900; redirect_before=r3.files.net.sets.lost.v6:now:wrong:ready ;;
        pending) redirect_pending=busy; mkdir -p busy ;;
        changed) layout=other ;;
        legacy) old_layout= ;;
        config) after=r3.edit.net.sets.new.v6:now:graph:ready ;;
        route) after=r3.files.route.sets.new.v6:now:graph:ready ;;
        sets) after=r3.files.net.more.new.v6:now:graph:ready ;;
        family) after=r3.files.net.sets.new.v6x:now:graph:ready ;;
        order) after=r3.files.net.sets.new.v6:now:foreign:ready ;;
        lost) after=r3.files.net.sets.new.v6:now:empty:reset ;;
        manual) proxy_action=resume ;;
        disabled) BYPASS_REDIRECT_DYNAMIC_SETS=0 ;;
        failed) redirect_failed=1 ;;
    esac
    check=$after
    if [ "$mode" = race ]; then check=shifted; fi
    """ + post + """
    exit 0
)
for case_name in ok expired expired_ready expired_wrong pending changed legacy config route sets family order lost manual disabled race failed; do
    probe "$case_name"
done
"""
    assert run(tmp_path, script) == ['stored ok', 'stored expired_ready']


def test_new_dns_member_survives_between_analysis_and_live_pair(monkeypatch):
    before = dump({'unblockvless': ['192.0.2.5'], 'unblockvless2': ['192.0.2.5']})
    arrival = before + 'add unblockvless2 192.0.2.9\n'
    calls = []

    def command(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(stdout=arrival, returncode=0)

    def cleanup(*, strict, run_command, delete_batch, read_members):
        assert run_command(['ipset', 'save']).stdout == before
        run_command(['ipset', 'save'])
        pytest.fail('a changed pair must invalidate the plan before deletion')

    monkeypatch.setattr(service_routes, 'cleanup_runtime_service_route_intersections', cleanup)
    with pytest.raises(RuntimeError, match='changed before cleanup'):
        service_routes.verified_runtime_cleanup(SETS, run_command=command, initial=before)
    assert calls == [['ipset', 'save']]


def test_mangle_digest_uses_complete_ordered_section(tmp_path):
    import hashlib

    (tmp_path / 'timeout').write_text('3600\n')
    (tmp_path / 'sets').write_text('create test hash:net\n')
    script = redirect_job().split('redirect_note()')[0] + """
signature=$(redirect_signature) || { echo invalid; exit 0; }
echo "$signature"
"""
    other = '*nat\n:PREROUTING ACCEPT [0:0]\n-A PREROUTING -m comment --comment "*mangle COMMIT"\nCOMMIT\n'
    body = '*mangle\n:PREROUTING ACCEPT [1:42]\n-A PREROUTING -j A\n-A PREROUTING -j B\nCOMMIT\n'
    # UPnP can leave large neighbouring tables around the same mangle
    # section. Exercise the real shell without a timing gate in CI.
    large = '*nat\n' + ''.join(
        f'-A PREROUTING -p tcp --dport {port} -j REDIRECT --to-ports 12345\n'
        for port in range(2000, 3100)) + 'COMMIT\n'
    for rules in (body + other, other + body, other + body + '*raw\nCOMMIT\n',
                  large + body, body + large):
        (tmp_path / 'rules').write_text(rules, newline='\n')
        signature, = run(tmp_path, script)
        normalized = body.replace('[1:42]', '')
        assert signature.split(':')[-2] == hashlib.sha256(normalized.encode()).hexdigest()
    for invalid in (body + body, other + body.removesuffix('COMMIT\n')):
        (tmp_path / 'rules').write_text(invalid, newline='\n')
        assert run(tmp_path, script) == ['invalid']


def test_ordered_scan_separates_digests_and_rejects_failed_reads(tmp_path):
    import hashlib

    def sha(text):
        return hashlib.sha256(text.encode()).hexdigest()

    (tmp_path / 'timeout').write_text('3600\n')
    (tmp_path / 'sets').write_text('create test hash:net\n')
    script = redirect_job().split('redirect_note()')[0] + """
signature=$(redirect_signature layout) || { echo invalid; exit 0; }
echo "$signature"
"""
    mangle = '*mangle\n:PREROUTING ACCEPT [7:22]\nCOMMIT\n'
    nat = '*nat\n:PREROUTING ACCEPT [1:0]\nCOMMIT\n'
    head = '*filter\n:FORWARD ACCEPT [0:0]\n'
    allow = '-A FORWARD -p tcp -m tcp --dport 7049 -j ACCEPT\n'
    deny = '-A FORWARD -j DROP\n'
    end = 'COMMIT\n'
    other = head + allow * 2 + deny + allow + end

    def normalized(text):
        return text.replace('[7:22]', '').replace('[1:0]', '').replace('[0:0]', '')

    for body, rest, rules in (
        (mangle, '', mangle), ('', nat, nat), (mangle, nat, nat + mangle),
        (mangle, nat + head + allow * 2 + deny + end, nat + mangle + other),
    ):
        (tmp_path / 'rules').write_text('# start\n' + rules + '# done\n', newline='\n')
        line, = run(tmp_path, script)
        layout, exact = line.split()
        common, _, digest, _ = exact.split(':')
        assert (layout, common.split('.')[-2], digest) == (
            sha(normalized(rules)), sha(normalized(rest)), sha(normalized(body) or '\n'))
    assert run(tmp_path, script.replace('cat rules;', 'cat rules; return 1;')) == ['invalid']
    for broken in ('', 'COMMIT\n', nat + nat, nat + '*raw\n', nat + 'trailing\n'):
        (tmp_path / 'rules').write_text(broken, newline='\n')
        assert run(tmp_path, script) == ['invalid']


def test_nat_repair_must_match_current_members_and_previous_order(tmp_path):
    policy = HOOK[HOOK.index('            # Only IPv4 and'):HOOK.index('            # A previous fixed point')]
    confirm = HOOK[HOOK.index('nat_repair_confirmed()'):HOOK.index('if [ -n "$nat_target" ] && reconcile')]
    job = confirm + """
probe() (
    last_digest=r3.files.net.sets.old.v6:before:graph:ready
    redirect_before=r3.files.net.sets.lost.v6:now:graph:ready
    repaired_signature=r3.files.net.sets.old.v6:now:graph:ready
    redirect_pending=queued
    age=20 nat_target= proxy_action= try_nat=1
    case "$1" in
        aged) age=900 ;;
        reset_dns) try_nat=0 ;;
        disabled) BYPASS_REDIRECT_DYNAMIC_SETS=0 ;;
        manual) proxy_action=resume ;;
        policy) redirect_before=r3.files.new.sets.lost.v6:now:graph:ready ;;
        family) redirect_before=r3.files.net.sets.lost.other:now:graph:ready ;;
        order) redirect_before=r3.files.net.sets.lost.v6:now:other:ready ;;
        stale) repaired_signature=$last_digest ;;
        moved) repaired_signature=r3.files.net.sets.old.v6:later:graph:ready ;;
    esac
    """ + policy + """
    case "$1" in
        queued) mkdir queued ;;
    esac
    mode=$1
    redirect_signature() {
        [ "$mode" != race ] || return 1
        [ "$mode" != late ] || mkdir queued
        echo "$repaired_signature"
    }
    if [ -n "$nat_target" ] && nat_repair_confirmed; then echo "$mode"; fi
    if [ -d queued ]; then rmdir queued; fi
)
for event in ok aged reset_dns disabled manual policy family order stale moved race queued late; do
    probe "$event"
done
"""
    assert run(tmp_path, job) == ['ok']


def test_cleanup_choice_agrees_with_service_coverage():
    rng = random.Random(72)
    for service in ('telegram', 'youtube', 'chatgpt_services', 'discord'):
        entries = sorted(service_routes.service_route_entries(service))
        assert entries
        for step in range(50):
            lists = {}
            for i, name in enumerate(service_routes.PROTOCOL_ROUTES.values()):
                count = (len(entries) if i < step else 0) if step < 3 else rng.randrange(len(entries) + 1)
                lists[name] = set(rng.sample(entries, count))
            state = service_routes.service_route_state(service, route_entries=lists)
            scores = state['routes']
            best = max(x['matched'] for x in scores.values())
            owners = [p for p in scores if best and scores[p]['matched'] == best]
            expected = owners[0] if len(owners) == 1 else ''
            assert service_routes._intersection_target_for_service(service, lists) == expected


@pytest.mark.parametrize('event', ['ok', 'header', 'member', 'priority', 'incomplete', 'partial'])
def test_cleanup_reads_live_snapshot_before_and_after_batch(monkeypatch, event):
    data = {p: set() for p in service_routes.PROTOCOL_ROUTES}
    data['vless'] = set(service_routes.service_route_entries('telegram'))
    data['vless-2'] = set(service_routes.service_route_entries('youtube'))
    monkeypatch.setattr(service_routes, '_read_all_routes', lambda *a, **k: data)
    addresses = ['149.154.167.51', '149.154.167.52']
    raw = dump({'unblockvless': addresses, 'unblockvless2': addresses})
    priority = next(iter(next(iter(routes.ROUTE_PRIORITY_IPSET_SETS.values())).values()))
    current = {
        'header': raw.replace('create unblockvless hash:net', 'create unblockvless hash:ip'),
        'member': raw + 'add unblockvless 192.0.2.17\n',
        'priority': raw + f'add {priority} 192.0.2.17\n',
        'incomplete': raw.rsplit('create ', 1)[0],
    }.get(event, raw)
    writes = []

    def command(argv, **kwargs):
        nonlocal current
        if argv == ['ipset', 'save']:
            return SimpleNamespace(returncode=0, stdout=current)
        assert argv == ['ipset', 'restore']
        writes.extend(kwargs['input'].splitlines())
        for line in writes[:1 if event == 'partial' else None]:
            current = current.replace('add ' + line[4:] + '\n', '')
        return SimpleNamespace(returncode=0)

    if event == 'ok':
        result, checked = service_routes.verified_runtime_cleanup(SETS, initial=raw, run_command=command)
        assert result['deleted_members'] == 2
        assert checked == dump({'unblockvless': addresses})
        assert len(writes) == 2
    elif event == 'partial':
        _, checked = service_routes.verified_runtime_cleanup(SETS, initial=raw, run_command=command)
        assert checked is None and len(writes) == 2
    else:
        with pytest.raises(RuntimeError):
            service_routes.verified_runtime_cleanup(SETS, initial=raw, run_command=command)
        assert not writes


@pytest.mark.parametrize('row', [
    'add unblockvless2 192.0.2.7/24',
    'add unblockvless2 192.0.2.7 nomatch',
    'add unblocktroj 192.0.2.7',
    'create unblockvless2 hash:net family inet',
])
def test_no_repeat_hint_for_nonhost_or_other_owner(row):
    verified = 'create unblockvless hash:net family inet\n'
    assert service_routes.repeated_host_rows(verified + row + '\n', verified, 1) is None


@pytest.mark.parametrize('case,expected', [
    ('same', '0 1'), ('policy', '1 0'), ('expired', '1 0'), ('header', '1 0'),
    ('race', '1 0'), ('changed', '3 1'), ('restore', '3 1'), ('winner', '1 0'),
])
def test_repeat_rechecks_live_sets_and_policy(tmp_path, case, expected):
    verified = ('create unblockvless hash:net family inet\n'
                'add unblockvless 192.0.2.7\n'
                'create unblockvless2 hash:net family inet\n')
    initial = verified + 'add unblockvless2 192.0.2.7\n'
    before, after, rows = service_routes.repeated_host_rows(initial, verified, 1)
    assert rows == '4'
    data = initial
    if case == 'header':
        data = data.replace('inet', 'inet6')
    if case == 'winner':
        data = data.replace('192.0.2.7', '192.0.2.8', 1)
    (tmp_path / 'scan').write_bytes(data.encode())
    (tmp_path / 'next').write_bytes(verified.encode())
    fn = SCHED[SCHED.index('try_repeated_overlap()'):SCHED.index('run_service_runtime_dedupe()')]
    result = run(tmp_path, fn.replace('ulimit -f 1024', ':') + f"""
RUNTIME_DEDUPE_LOCK_DIR=. REDIRECT_LOCK_DIR=./unused
repeat_rows={rows} repeat_before={before} repeat_after={after}
repeat_code=valid policy_before=valid repeat_ts=1 now=2 DEDUP_FORCE_INTERVAL_SECONDS=900
repeat_result=final last_signature=final repeat_source=input dedupe_input=input
mode={case}
[ "$mode" != expired ] || now=901
stage_mark() {{ :; }}
unblock_ipset_running() {{ return 1; }}
repeat_policy() {{ if [ "$mode" = policy ]; then echo new; else echo valid; fi; }}
ipset() {{
    if [ "$1" = restore ]; then
        cat > applied
        [ "$mode" != restore ]
    elif [ -e applied ] || [ "$mode" = race ]; then
        cat next
        if [ "$mode" = changed ]; then echo changed; fi
    else cat scan
    fi
}}
try_repeated_overlap
status=$?
applied=0
[ ! -e applied ] || applied=1
echo "$status $applied"
""")
    assert result == [expected]
    if expected.endswith(' 1'):
        assert (tmp_path / 'applied').read_text().splitlines() == ['del unblockvless2 192.0.2.7']


def test_only_generated_nat_appends_replayed_on_partial_restore(tmp_path):
    fn = HOOK[HOOK.index('batch_rules="" nat_rules=""'):HOOK.index('# Record only the writes')]
    result = run(tmp_path, fn + r"""
TELEGRAM_CALL_ROUTE_CHAIN=LOCAL
mangle_only=0
iptables() { echo "$*"; }
restore_additions() { return 1; }
call_route_append -p udp -j RETURN
flush_call_batch nat "$nat_rules" LOCAL
mangle_only=1
call_route_append -j DROP
mangle_only=0
call_route_append -j 'RETURN bad' && exit 3
[ "$redirect_failed" = 1 ] && [ "$nat_rules" = "-A LOCAL -p udp -j RETURN
" ]
""")
    assert result == ['-w -t nat -F LOCAL', '-t nat -A LOCAL -p udp -j RETURN']


def test_scoped_forward_return_needs_matching_upnp_pair(tmp_path):
    (tmp_path / 'timeout').write_text('3600\n')
    (tmp_path / 'sets').write_text('create test hash:net\n')
    job = redirect_job().split('redirect_note()')[0] + """
redirect_signature layout || exit 1
"""
    nat = ('-A _NDM_UPNP_NAT_0 -p tcp -m set --match-set inbound src,dst '
           '-m tcp --dport 2222 -j DNAT --to-destination 192.0.2.8:8443\n')
    allow = ('-A _NDM_UPNP_FORWARD_0 -d 192.0.2.8/32 -p tcp -m set --match-set inbound src,dst '
             '-m tcp --dport 8443 -j ACCEPT\n')
    skip = '-A _NDM_ALT_FWD -d 192.0.2.8/32 -o br0 -j RETURN\n'

    def scan(mapping='', forward='', extra=''):
        text = ('*filter\n:FORWARD ACCEPT [0:0]\n' + extra + forward + 'COMMIT\n'
                '*nat\n:PREROUTING ACCEPT [0:0]\n' + mapping + 'COMMIT\n'
                '*mangle\n:PREROUTING ACCEPT [0:0]\nCOMMIT\n')
        (tmp_path / 'rules').write_text(text, newline='\n')
        line, = run(tmp_path, job)
        return line.split()

    layout, exact = scan()
    valid, updated = scan(nat, allow, skip)
    assert layout == valid and updated != exact
    for mapping, forward, extra in [
        ('', allow, skip), (nat, '', skip), (nat, allow, skip + skip),
        (nat, allow.replace('8443', '8444'), skip),
        (nat, allow.replace('tcp', 'udp'), skip),
        (nat, allow.replace('inbound', 'another'), skip),
        (nat, allow, skip.replace('.8/', '.9/')),
        (nat, allow, skip.replace('/32', '/24')),
        (nat, allow, skip.replace('RETURN', 'DROP')),
        (nat, allow, skip.replace(' -o ', ' -i ')),
    ]:
        assert scan(mapping, forward, extra)[0] != layout


@pytest.mark.parametrize('case,expected', [
    ('timeout', '0 1'), ('reorder', '0 1'), ('unrelated', '0 1'),
    ('header', '1 0'), ('lost', '1 0'), ('nomatch', '1 0'), ('policy', '1 0'),
    ('winner', '1 0'), ('repair', '1 0'), ('race', '1 0'), ('post', '3 1'),
    ('restore', '3 1'), ('priority', '1 0'), ('deadline', '1 0'),
])
def test_changed_snapshot_uses_current_host_identity_only(tmp_path, case, expected):
    a, b = 'unblockvless', 'unblockvless2'
    ip = '192.0.2.3'
    new = '198.51.100.5'
    foreign = 'create extra hash:ip timeout 20\nadd extra 203.0.113.3 timeout '
    first = dump({a: [ip], b: [ip]}) + foreign + '19\n'
    checked = dump({a: [ip]}) + foreign + '18\n'
    before, after, rows, headers, pairs = service_routes.repeated_host_rows(first, checked, 1, SETS)
    assert pairs == b + ':' + ip
    assert not service_routes.repeated_host_rows(first, checked, 33, SETS)
    assert not service_routes.repeated_host_rows(first, checked, 1, SETS + ['absent'])
    scan = dump({a: [ip], b: [new, ip]}) + foreign + '14\n'
    if case == 'reorder':
        scan = dump({a: [ip], b: [ip, new]}) + foreign + '12\n'
    if case == 'timeout':
        scan = first.replace('19\n', '15\n')
    if case == 'winner':
        scan = scan.replace('add ' + a + ' ' + ip + '\n', '')
    if case == 'header':
        scan = scan.replace('hash:net', 'hash:ip')
    if case == 'nomatch':
        scan = scan.replace(new, new + ' nomatch')
    if case == 'lost':
        scan = scan.replace('create ' + a + ' hash:net family inet\n', '')
    if case == 'repair':
        (tmp_path / 'repair').mkdir()
    (tmp_path / 'scan').write_bytes(scan.encode())
    (tmp_path / 'next').write_bytes(scan.replace('add ' + b + ' ' + ip + '\n', '').encode())
    fn = SCHED[SCHED.index('try_repeated_overlap()'):SCHED.index('run_service_runtime_dedupe()')]
    result = run(tmp_path, fn.replace('ulimit -f 1024', ':') + f"""
RUNTIME_DEDUPE_LOCK_DIR=. REDIRECT_LOCK_DIR=./repair ROUTE_IPSET_SIGNATURE_SETS='{' '.join(SETS)}'
repeat_rows={rows} repeat_before={before} repeat_after={after} repeat_headers={headers} repeat_pairs={pairs}
repeat_code=valid policy_before=valid repeat_ts=1 now=2 DEDUP_FORCE_INTERVAL_SECONDS=900
repeat_result=final last_signature=final repeat_source=input dedupe_input=input
mode={case}
[ "$mode" != deadline ] || now=901
[ "$mode" != priority ] || dedupe_input=new
stage_mark() {{ :; }}
unblock_ipset_running() {{ return 1; }}
repeat_policy() {{ if [ "$mode" = policy ]; then echo new; else echo valid; fi; }}
ipset() {{
    if [ "$1" = restore ]; then
        cat > applied
        [ "$mode" != restore ]
    elif [ -e applied ]; then
        sed 's/timeout 14$/timeout 10/' next
        if [ "$mode" = post ]; then echo 'add unblockvless 192.0.2.8'; fi
    else
        cat scan
        if [ "$mode" = race ]; then echo 'add unblockvless 192.0.2.8'; fi
    fi
}}
try_repeated_overlap
status=$?
applied=0
[ ! -e applied ] || applied=1
echo "$status $applied"
""")
    assert result == [expected]
    if expected.endswith(' 1'):
        assert (tmp_path / 'applied').read_text().splitlines() == ['del ' + b + ' ' + ip]


@pytest.mark.parametrize('partial', [False, True])
def test_tcp_udp_single_restore_still_verifies_both(monkeypatch, partial):
    data = {p: set() for p in service_routes.PROTOCOL_ROUTES}
    data['vless'] = set(service_routes.service_route_entries('telegram'))
    data['vless-2'] = set(service_routes.service_route_entries('youtube'))
    monkeypatch.setattr(service_routes, '_read_all_routes', lambda *a, **k: data)
    addr = ['149.154.167.51']
    raw = dump({n: addr for n in ('unblockvless', 'unblockvless2', 'unblockvlessudp', 'unblockvless2udp')})
    current, calls = raw, []

    def command(argv, **kwargs):
        nonlocal current
        calls.append(argv[1])
        if argv[1] == 'save':
            return SimpleNamespace(returncode=0, stdout=current)
        rows = kwargs['input'].splitlines()
        assert sorted(rows) == ['del unblockvless2 ' + addr[0], 'del unblockvless2udp ' + addr[0]]
        for row in rows[:1 if partial else None]:
            current = current.replace('add ' + row[4:] + '\n', '')
        return SimpleNamespace(returncode=0)

    result, checked = service_routes.verified_runtime_cleanup(SETS, initial=raw, run_command=command)
    assert calls == ['save', 'restore', 'save']
    if partial:
        assert checked is None
    else:
        assert result['deleted_members'] == 2
        assert checked == dump({'unblockvless': addr, 'unblockvlessudp': addr})

def test_filtered_digest_preserves_foreign_boundaries_and_prefix_widths(tmp_path):
    import hashlib

    raw = dump({
        'unblockvless': ['10.0.0.0/8', '198.51.100.0/24', '172.16.0.0/12'],
        'unblockvless2': ['10.3.2.1', '172.23.1.2', '203.0.113.7', '198.51.100.8'],
        'unblocktrojudp': ['192.0.2.0/25'],
        'unblockvlessudp': ['192.0.2.15'],
    })
    foreign = 'create extra hash:ip timeout 20\n'
    for i in range(3):
        rows = raw.splitlines(keepends=True)
        rows.insert((0, 4, len(rows))[i], 'add extra 192.0.2.71 timeout 17\n')
        text = foreign + ''.join(rows)
        (tmp_path / 'snapshot').write_bytes(text.encode())
        result = service_routes.verified_route_digest(text, SETS)
        assert result[0] == hashlib.sha256(text.encode()).hexdigest()
        assert result[1] == hashlib.sha256((foreign + raw).encode()).hexdigest()
        assert run(tmp_path, sched() + 'data=snapshot\nruntime_ipset_save_signature\n') == [result[2]]


@pytest.mark.parametrize('change', ['fresh', 'foreign', 'same', 'expired', 'no_hint', 'opposite'])
def test_new_vless_group_only_selects_parser(tmp_path, change):
    # Keep a successful removal in the scheduler but invalidate the raw cache.
    work = tmp_path / 'l'
    work.mkdir()
    a, b = 'unblockvless', 'unblockvless2'
    old = '149.154.167.9'
    new = '149.154.167.5'
    base = ['10.9.%d.%d' % divmod(i, 250) for i in range(1700)]
    raw = dump({a: base + ['149.154.160.0/20'] + (['192.0.2.4'] if change == 'opposite' else []),
                b: [] if change in ('foreign', 'opposite') else [old if change == 'same' else new]})
    raw += 'create extra hash:ip timeout 20\nadd extra 192.0.2.13 timeout 10\n'
    (tmp_path / 'snapshot').write_bytes(raw.encode())
    probe = sched() + f'''
data=snapshot
dedupe_locked=1
RUNTIME_DEDUPE_LOCK_DIR=l
UNBLOCK_DIR=/opt/etc/unblock
BOT_DIR=/opt/etc/bot
repeat_ts=100
now={1000 if change == 'expired' else 101}
repeat_pairs={b}:{old}
repeat_result=previous
repeat_count={0 if change != 'no_hint' else '-'}
keep_initial=1 runtime_ipset_signature
'''
    value, = run(tmp_path, probe)
    if change == 'fresh':
        import hashlib
        assert value == 'pending-' + hashlib.sha256(raw.encode()).hexdigest()
        assert not (tmp_path / 'state').exists()
        assert not (tmp_path / 'state.input').exists()
    else:
        assert value == service_routes.verified_route_digest(raw, SETS)[2]
    assert (work / 'scan').read_bytes() == raw.encode()

@pytest.mark.parametrize('mode,rc', [
    ('absent', 3), ('changed', 3), ('unsupported', 5), ('same', 4), ('fresh', 0),
])
def test_deferred_scan_validated_before_cleanup(tmp_path, monkeypatch, mode, rc):
    import hashlib
    data = dump({'unblockvless2': ['192.0.2.9']})
    if mode == 'unsupported':
        data = dump({'unblockvless2': ['192.0.2.9 timeout 10']})
    path = tmp_path / 'scan'
    path.write_bytes(data.encode())
    raw = hashlib.sha256(data.encode()).hexdigest()
    signature = service_routes.verified_route_digest(data, SETS)
    previous = signature[2] if mode == 'same' else 'x' * 64
    verified = tmp_path / 'verified.save'
    args = ['-', str(verified), ' '.join(SETS), '1',
            '' if mode == 'absent' else str(path),
            '0' * 64 if mode == 'changed' else raw, previous]
    monkeypatch.setattr(sys, 'argv', args)
    code = SCHED.split('from service_routes import verified_runtime_cleanup\n', 1)[1]
    prefix = code.split('result, verified = verified_runtime_cleanup(', 1)[0]
    context = {'service_routes': service_routes, 'sys': sys}
    if rc:
        with pytest.raises(SystemExit) as stopped:
            exec(prefix, context)
        assert stopped.value.code == rc
    else:
        exec(prefix, context)
        assert context['initial'] == data
    assert Path(str(verified) + '.input').exists() == (mode in ('fresh', 'same'))
    assert not verified.exists()


def test_pending_signature_never_acknowledged(tmp_path):
    assert run(tmp_path, sched() + """
clock=12
dedupe_input='v5;contents=x;runtime_ipsets=pending-xyz'
mark_runtime_dedupe_done || echo blocked
""") == ['blocked']
    assert not (tmp_path / 'state').exists()


@pytest.mark.parametrize('last', ['0', '02', 'unknown', '', '1001', '100', '101'])
def test_same_digest_defers_to_original_forced_deadline(tmp_path, last):
    result = run(tmp_path, sched() + f"""
now=1000
last_run_at='{last}'
if runtime_dedupe_expired; then echo due; else echo wait; fi
""")
    assert result == (['wait'] if last == '101' else ['due'])
