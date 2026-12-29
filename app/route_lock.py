"""Cold recovery for abandoned Entware work directories. Never signal a PID."""
import os
from pathlib import Path
import stat
import sys
import time


def identity(pid):
    fields = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
    return fields[19]


def recover(path, kind, seconds):
    """Remove only an unchanged abandoned workspace, serialized on its inode."""
    import fcntl

    root = Path(path)
    allowed = {'pid', 'started_at', 'owner'}
    if kind == 'dedupe':
        allowed.update(('scan', 'input', 'verified.save', 'priority.save', 'priority.pairs', 'priority'))
    elif kind == 'dns':
        allowed.update(('answers', 'owners', 'batch'))
    elif kind == 'scheduler':
        allowed.add('heartbeat')
    elif kind == 'ipset':
        allowed.add('generation')
    else:
        return False

    def snapshot():
        entries = {}

        def check(item, directory):
            meta = item.lstat()
            valid = stat.S_ISDIR(meta.st_mode) if directory else stat.S_ISREG(meta.st_mode)
            if not valid or meta.st_uid != os.geteuid() or (not directory and meta.st_nlink != 1):
                raise ValueError('foreign lock entry')
            entries[item] = (meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_ctime_ns)

        check(root, True)
        for entry in root.iterdir():
            if entry.name not in allowed:
                raise ValueError('unknown lock entry')
            subdir = entry.name == 'priority'
            check(entry, subdir)
            if subdir:
                for child in entry.iterdir():
                    if child.name not in ('answers', 'owners', 'delta', 'sets'):
                        raise ValueError('unknown work file')
                    check(child, False)
        return entries

    def abandoned(entries):
        pid = None
        age = time.time() - entries[root][2] / 1e9
        if root / 'pid' in entries:
            pid = int((root / 'pid').read_text())
            if pid < 2:
                return False
        if root / 'owner' in entries:
            saved, start, boot, uptime = (root / 'owner').read_text().split()
            if pid not in (None, int(saved)) or int(saved) < 2:
                return False
            pid = int(saved)
            if boot != Path('/proc/sys/kernel/random/boot_id').read_text().strip():
                return True
            age = float(Path('/proc/uptime').read_text().split()[0]) - int(uptime)
            try:
                if identity(pid) == start:
                    return False
            except FileNotFoundError:
                pass
        elif pid:
            try:
                os.kill(pid, 0)
                return False
            except ProcessLookupError:
                pass
        return age >= seconds

    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = snapshot()
        if before[root][1] != os.fstat(fd).st_ino or not abandoned(before):
            return False
        time.sleep(.12)
        if snapshot() != before or not abandoned(before):
            return False
        # No new mkdir can win until the empty root is removed.
        for entry in reversed(before):
            if entry in (root, root / 'priority'):
                entry.rmdir()
            else:
                entry.unlink()
        return True
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        sys.exit(0 if recover(sys.argv[1], sys.argv[2], int(sys.argv[3])) else 1)
    except (OSError, ValueError, IndexError, OverflowError, ImportError):
        sys.exit(1)
