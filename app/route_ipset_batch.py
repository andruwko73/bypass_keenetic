"""Batch legacy hash:net overlap removal without one process per member.

Kernel hash_net*_test treats a host as a longest-prefix lookup, but an
explicit network as an exact prefix lookup. Preserve that distinction.
"""
import ipaddress
from pathlib import Path
import re
import socket
import subprocess
import sys


def network_key(value):
    # Keep the exact prefix for an explicit network. Most entries are
    # single IPv4 hosts, which need no Python network object.
    if '/' not in value and ':' not in value:
        try:
            return 4, 32, int.from_bytes(socket.inet_pton(socket.AF_INET, value), 'big')
        except OSError as exc:
            raise ValueError('Invalid IPv4 host') from exc
    net = ipaddress.ip_network(value, strict=False)
    return net.version, net.prefixlen, int(net.network_address)


class NetIndex:
    def __init__(self, entries):
        self.prefixes = {4: {}, 6: {}}
        for value in entries:
            version, prefix, address = network_key(value)
            self.prefixes[version].setdefault(prefix, set()).add(address)

    def contains(self, value):
        version, prefix, address = network_key(value)
        index = self.prefixes[version]
        width = 32 if version == 4 else 128
        if prefix != width:
            return address in index.get(prefix, ())
        for bits, networks in index.items():
            shift = width - bits
            if (address >> shift) << shift in networks:
                return True
        return False


def members(dump, name):
    values = []
    for line in dump.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == 'create':
            if fields[1:3] != [name, 'hash:net'] or 'timeout' in fields:
                raise ValueError('Unsupported set type')
        elif fields[0] == 'add':
            if len(fields) != 3 or fields[1] != name:
                raise ValueError('Extended entries require kernel fallback')
            network_key(fields[2])
            values.append(fields[2])
    return values


def remove_overlaps(pairs, *, run=subprocess.run):
    names = sorted({name for pair in pairs for name in pair})
    if len(names) > 32 or not all(re.fullmatch(r'[a-zA-Z0-9_]{1,31}', name) for name in names):
        raise ValueError('Invalid set name')
    snapshots = {}
    for name in names:
        result = run(['ipset', 'save', name], capture_output=True, text=True, timeout=5, check=False)
        snapshots[name] = members(result.stdout, name) if result.returncode == 0 else None
    commands = []
    for loser, winner in pairs:
        if snapshots[loser] is None or snapshots[winner] is None:
            continue
        index = NetIndex(snapshots[winner])
        kept = []
        for value in snapshots[loser]:
            if index.contains(value):
                commands.append('del ' + loser + ' ' + value)
            else:
                kept.append(value)
        snapshots[loser] = kept
    if commands:
        run(['ipset', 'restore', '-exist'], input='\n'.join(commands) + '\n',
            capture_output=True, text=True, timeout=15, check=True)
    return len(commands)


if __name__ == '__main__':
    try:
        pairs = [tuple(line.split()) for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()]
        if any(len(pair) != 2 for pair in pairs):
            raise ValueError('Invalid pair')
        remove_overlaps(pairs)
    except Exception:
        # Caller retains the old kernel-based loop for unsupported set options.
        sys.exit(1)
