"""Exercise the scheduler's exact cache bootstrap without reading router data."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(os.name != 'posix' or sys.implementation.name != 'cpython',
                    reason="The target runtime uses POSIX symlinks and CPython")
def test_route_cache_validates_source_and_fails_open(tmp_path):
    script = (Path(__file__).parents[1] / 'app/S99unblock').read_text('utf8')
    start = script.index('def prepare_route_cache():')
    last_import = 'from service_routes import verified_runtime_cleanup'
    code = script[start:script.index(last_import, start) + len(last_import)]
    root = tmp_path / 'modules'
    root.mkdir()
    prefix = str(tmp_path / 'cache-')
    code = code.replace('/opt/etc/bot', str(root)).replace('/tmp/bypass-route-', prefix)
    cache = Path(prefix + sys.implementation.cache_tag)
    for name in ('protocol_catalog', 'service_catalog', 'unblock_lists', 'route_intersections'):
        (root / (name + '.py')).write_text('', encoding='utf8')
    src = root / 'service_routes.py'
    def run(value, cached):
        src.write_text(f'verified_runtime_cleanup = {value}\n', encoding='utf8')
        os.utime(src, (1700000000, 1700000000))
        program = f'import sys\nsys.path.insert(0,{str(root)!r})\n' + code
        program += f'\nassert verified_runtime_cleanup == {value}\n'
        program += f'assert (sys.path[0] == {str(cache)!r}) == {cached!r}\n'
        program += 'assert sys.pycache_prefix is None and sys.dont_write_bytecode\n'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', program], check=True, timeout=10)
    run(1, True)
    run(2, True)
    run(1, True)
    pyc = Path(importlib.util.cache_from_source(str(cache / src.name)))
    pyc.write_bytes(pyc.read_bytes()[:16])
    run(1, False)
    cache.chmod(0o755)
    run(3, False)
    assert not (root / '__pycache__').exists()
