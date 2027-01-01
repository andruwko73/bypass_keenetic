"""Never touch host networking, even when the host has ip6tables installed."""
import os
from pathlib import Path
import shutil
import subprocess as sp

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
pytestmark = pytest.mark.skipif(os.name != 'posix', reason='Linux netfilter shell contracts')


def tool(root, name, script):
    path = root / name
    path.write_text('#!/bin/sh\n' + script + '\n')
    path.chmod(0o700)
    return str(path)


def sandbox(tmp_path):
    for exe in ('mkdir', 'cat', 'rm', 'rmdir', 'date', 'awk', 'mv', 'grep'):
        (tmp_path / exe).symlink_to(shutil.which(exe))
    return dict(PATH=str(tmp_path), REDIRECT_LOCK_DIR=str(tmp_path / 'lock'),
                UDP_POLICY_CONFIG='/dev/null', type='ip6tables', table='filter',
                COUNT=str(tmp_path / 'count'), HOME=str(tmp_path))


@pytest.mark.parametrize('case,expected,inserts', [
    ('absent', 0, 0), ('empty', 0, 0), ('ready', 0, 0), ('insert', 0, 2),
    ('drop', 0, 4), ('deny', 1, 4), ('delete', 1, 2),
])
def test_ipv6_hook(tmp_path, case, expected, inserts):
    env = dict(sandbox(tmp_path), CASE=case)
    tool(tmp_path, 'ipset', '''[ "$CASE" != empty ] || exit 1
if [ "$2" = -n ]; then echo unblockvless6; else [ "$2" = unblockvless6 ]; fi''')
    tool(tmp_path, 'ip6tables-save', '''[ "$CASE" = ready ] || exit 1
echo '*filter'
echo ':FORWARD ACCEPT [0:0]'
for p in udp tcp; do
    echo "-A FORWARD -p $p -m set --match-set unblockvless6 dst -m $p --dport 443 -j DROP"
done
echo COMMIT''')
    if case != 'absent':
        tool(tmp_path, 'ip6tables', '''echo "$1" >> "$COUNT"
case "$1:$CASE" in
-C:delete|-I:delete|-I:insert) exit 0 ;;
-I:drop) case "$*" in *DROP) exit 0 ;; esac ;;
esac
exit 1''')
    rc = sp.run(['/bin/bash', APP / '100-redirect.sh'], env=env, timeout=10).returncode
    assert rc == expected
    assert not Path(env['REDIRECT_LOCK_DIR']).exists()
    count = tmp_path / 'count'
    assert (count.read_text().splitlines().count('-I') if count.exists() else 0) == inserts


@pytest.mark.parametrize('fault,expected', [('once', 0), ('persistent', 1)])
def test_install_retry_keeps_working_ipv4(tmp_path, fault, expected):
    env = dict(sandbox(tmp_path), FAULT=fault)
    env['BYPASS_REDIRECT_SCRIPT'] = tool(tmp_path, 'hook', '''echo "$table" >> "$COUNT"
[ "$table" = filter ] || exit 0
[ "$FAULT" = once ] && [ -f "$COUNT.retry" ] && exit 0
: > "$COUNT.retry"
exit 1''')
    env['BYPASS_IPSET_BOOT_SCRIPT'] = tool(tmp_path, 'sets', 'exit 0')
    code = '. "$1"; sleep(){ :; }; bypass_runtime_network_ready(){ return 0; }; bypass_apply_runtime_network_rules'
    assert sp.run(['/bin/bash','-c',code,'test',APP/'update_runtime_guard.sh'],
                  env=env, timeout=10).returncode == expected
    assert Path(env['COUNT']).read_text().splitlines() == ['nat','mangle']+['filter']*(4 if expected else 2)


def test_only_neutral_forward_tail_can_be_ignored():
    source = (APP / '100-redirect.sh').read_text(encoding='utf8')
    scan = source.split('    scan=$(iptables-save', 1)[1].split("') || exit 1", 1)[0]
    piece = scan[scan.index('        function keep_layout'):]
    def signature(rules='', policy='ACCEPT'):
        table = '*filter\n:FORWARD ' + policy + ' [0:0]\n' + rules + 'COMMIT\n'
        return sp.check_output(['awk', piece], input=table, text=True).splitlines()[0]
    allowed = '-A FORWARD -p tcp -m tcp --dport 7049 -j ACCEPT\n'
    deny = '-A FORWARD -j DROP\n'
    assert signature(allowed) == signature()
    assert signature(deny+allowed) == signature(deny)
    assert signature(allowed+deny) != signature(deny)
    assert signature(allowed, 'DROP') != signature('', 'DROP')
    assert signature(allowed.replace('FORWARD', 'INPUT')) != signature()
    assert signature(allowed+'-A FORWARD -j OTHER\n') != signature('-A FORWARD -j OTHER\n')
