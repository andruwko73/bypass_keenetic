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
route_file_signature() { printf '%s' "$1"; }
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


@pytest.mark.parametrize('rc,text', [(1, dump({})), (0, ''), (0, 'add unblockvless 192.0.2.1')])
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
        assert installed.count('--to-ports 20841\n') == 2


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
    fragment = HOOK[HOOK.index('ipset create unblockhy2 hash:net'):
                    HOOK.index('remove_vless_priority_redirect_rules()')]
    shell = """
ipset() { :; }
refresh_transparent_udp_quic_reject() { :; }
iptables() {
    case "$*" in
        *"-C PREROUTING"*"--to-ports 2") test ! -e "gone-$7" ;;
        *"-I PREROUTING"*) echo "$*" ;;
        *) return 1 ;;
    esac
}
delete_redirect_rule() {
    echo "$*"
    touch "gone-$7"
}
hysteria2_key_path=test
"""
    for mode, port in [('old', '10841'), ('custom', '20841')]:
        where = tmp_path / mode
        where.mkdir()
        actual = run(where, shell + fragment.replace('10841', port))
        expected = ['-t nat -D PREROUTING -w -p ' + proto +
                    ' -m set --match-set unblockhy2 dst -j REDIRECT --to-ports 2'
                    for proto in ['tcp', 'udp']]
        expected += ['-I PREROUTING -w -t nat -p ' + proto +
                     ' -m set --match-set unblockhy2 dst -j REDIRECT --to-ports ' + port
                     for proto in ['tcp', 'udp']]
        assert actual == expected
