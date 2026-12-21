"""Build the optional Mini App package from a fixed allowlist on the development PC."""

import argparse
import gzip
import io
import hashlib
import re
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "bk_mini"
SOURCES = ("__init__.py", "access.py", "bridge.py", "server.py")
ASSETS = ("index.html", "mini.css", "mini.js")


def files(root=ROOT):
    for name in SOURCES + ASSETS:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(name)
        data = path.read_bytes()
        if name in SOURCES:
            compile(data, name, "exec")
        else:
            data = gzip.compress(data, compresslevel=9, mtime=0)
            name += ".gz"
        yield "bk_mini/" + name, data


def build(output):
    with output.open("xb") as target:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=target, mtime=0
        ) as compressed:
            with tarfile.open(mode="w", fileobj=compressed) as bundle:
                for name, data in files():
                    item = tarfile.TarInfo(name)
                    item.size = len(data)
                    item.mode = 0o600
                    bundle.addfile(item, io.BytesIO(data))


def sync():
    """Refresh the allowlist from public source files before making a release."""
    manager = ROOT.parents[1] / "app" / "mini_manager.py"
    content = manager.read_text(encoding="utf-8")
    lines = ["SOURCES = {"]
    for name in SOURCES + ASSETS:
        data = (ROOT / name).read_bytes()
        lines.append(
            f'    "{name}": ({len(data)}, "{hashlib.sha256(data).hexdigest()}"),'
        )
    lines.append("}")
    updated, count = re.subn(
        r"(?ms)^SOURCES = \{.*?\}", "\n".join(lines), content, count=1
    )
    if count != 1:
        raise ValueError("manifest missing")
    manager.write_bytes(updated.encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--sync", action="store_true")
    args = parser.parse_args()
    if args.sync:
        sync()
    if args.output:
        build(args.output)
    elif not args.sync:
        parser.error("provide output or --sync")
