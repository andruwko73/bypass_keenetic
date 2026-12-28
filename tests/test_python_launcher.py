"""Check retained memory before the router application's first import. Linux only."""
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
ENTRY = """import ctypes, gc, os, sys
gc.collect()
libc = ctypes.CDLL(None)
if hasattr(libc, "malloc_trim"):
    libc.malloc_trim(0)
with open("/proc/self/status") as stream:
    rss = next(int(row.split()[1]) for row in stream if row.startswith("VmRSS:"))
print(sys.version_info.major, sys.version_info.minor, rss)
raise SystemExit(0)
"""


def service_command():
    text = (APP / 'S99telegram_bot').read_text(encoding='utf-8')
    block = text[text.index("        launcher='"):text.index('        pid=$!')]
    assert 'runpy.run_path(' in block
    assert re.search(r'python3\s+-c\s+"\$launcher"\s+"\$MAIN_SCRIPT"', block)
    return block


def test_service_launch_contract():
    service_command()


@pytest.mark.skipif(sys.platform != 'linux' or platform.python_implementation() != 'CPython',
                    reason='Linux CPython process accounting')
def test_retained_memory_at_entry(tmp_path):
    # Compile the production file but exit before executing any application code.
    # VmHWM would include temporary parse allocations even when properly released.
    shell = ['busybox', 'ash'] if shutil.which('busybox') else ['sh']
    runner = 'MAIN_SCRIPT="$1"\nLOG_FILE="$2"\n' + service_command() + '\nwait "$!"'
    env = dict(os.environ)
    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env['PATH']
    env.update(PYTHONNODEBUGRANGES='1', MALLOC_ARENA_MAX='1',
               MALLOC_TRIM_THRESHOLD_='262144', PYTHONDONTWRITEBYTECODE='1')
    entry = tmp_path / 'main.py'
    log = tmp_path / 'result'
    program = (APP / 'bot.py').read_text(encoding='utf-8')
    assert not re.search(r'(?m)^from __future__ import ', program), 'move ENTRY after future imports'

    def sample(body, direct=False):
        entry.write_text(ENTRY + body, encoding='utf-8')
        log.write_text('', encoding='utf-8')
        if direct:
            command = [sys.executable, str(entry)]
        else:
            command = [*shell, '-c', runner, 'test', str(entry), str(log)]
        proc = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True,
                              text=True, timeout=20, check=True)
        output = proc.stdout if direct else log.read_text(encoding='utf-8')
        major, minor, rss = map(int, output.split())
        assert (major, minor) == sys.version_info[:2]
        return rss

    results = [(sample(''), sample(program), sample(program, direct=True))
               for _ in range(3)]
    base, service, direct = (statistics.median(col) for col in zip(*results))
    print(f'entry RSS KiB: stub={base}, service={service}, direct={direct}')
    # Bound compiler overhead against the same interpreter and stub, independent
    # of absolute RSS or future improvements to direct script execution.
    assert service - base < 12 * 1024, results


@pytest.mark.skipif(sys.platform == 'win32', reason='requires POSIX sh')
@pytest.mark.parametrize('filename,dirname,next_step', [
    ('bootstrap/install.sh', 'TMP_DIR', 'cp "$TMP_DIR/main.py"'),
    ('script.sh', 'stage_dir', 'stage_static_assets || exit 1'),
])
def test_service_checked_before_install(tmp_path, filename, dirname, next_step):
    source = (APP.parent / filename).read_text(encoding='utf-8')
    download = source.index('$(repo_file_url S99telegram_bot)')
    start = source.index('\n', download)
    end = source.index('\n', source.index('\n' + ('    ' if dirname == 'stage_dir' else '') + 'fi\n', start) + 1)
    assert end < source.index(next_step, download)
    excerpt = source[start:end]
    assert 'runpy' in excerpt and 'MAIN_SCRIPT' in excerpt
    service = (APP / 'S99telegram_bot').read_text(encoding='utf-8')
    old = service.replace('python3 -c "$launcher"', 'python3')
    no_runner = service.replace('runpy.run_path(', 'broken(')
    target = tmp_path / 'S99telegram_bot'
    for shell in [['sh']] + ([['busybox', 'ash']] if shutil.which('busybox') else []):
        for text, expected in [(service, 0), (old, 1), (no_runner, 1)]:
            target.write_text(text, encoding='utf-8')
            proc = subprocess.run([*shell, '-c', excerpt], cwd=tmp_path, capture_output=True,
                                  env={**os.environ, dirname: str(tmp_path)}, timeout=5)
            assert proc.returncode == expected
