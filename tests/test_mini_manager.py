"""Offline installation, optional updates and rollback of the private panel."""

import hashlib
import json
import os
from pathlib import Path
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "extras")]
import managed_state_snapshot as snapshots
import mini_manager as mm
import mini_package
from test_mini_app import fixture

SRC = ROOT / "extras/bk_mini"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(mm, "download", lambda name, ref: (SRC / name).read_bytes())
    monkeypatch.setattr(mm, "port_free", lambda port: None)
    monkeypatch.setattr(mm, "resources", lambda root: None)
    if os.name == "nt":
        monkeypatch.setattr(mm, "private_file", lambda path: None)
        monkeypatch.setattr(mm, "sync_dir", lambda root: None)
        monkeypatch.setattr(mm, "layout", lambda p: None)
        monkeypatch.setattr(os, "fchmod", lambda *a: None, raising=False)
    return tmp_path


def setup(root):
    mm.provision("https://mini.example", 18529, lambda: None, root)
    return root / mm.NAME, root / "bk_mini.json"


def test_manifest_build_matches_actual_archive(lab):
    assert set(mm.SOURCES) == set(mini_package.SOURCES + mini_package.ASSETS)
    for name, (size, digest) in mm.SOURCES.items():
        b = (SRC / name).read_bytes()
        assert (len(b), hashlib.sha256(b).hexdigest()) == (size, digest)
    mm.build(lab / mm.NAME, source=SRC)
    mm.verify(lab / mm.NAME)
    for f in ("a", "b"):
        mini_package.build(lab / f)
    assert (lab / "a").read_bytes() == (lab / "b").read_bytes()
    with tarfile.open(lab / "a") as t:
        assert all(t.extractfile(m).read() == (lab / m.name).read_bytes() for m in t)


def test_no_module_by_default(lab, monkeypatch):
    monkeypatch.setattr(mm, "download", lambda *a: pytest.fail("network"))
    mm.stage_update(lab, "main", root=lab)
    assert not list(lab.iterdir())


@pytest.mark.parametrize("enabled,write", [(False, False), (True, False), (True, True)])
def test_setup_and_two_updates_keep_access(lab, enabled, write):
    folder, cfg = setup(lab)
    initial = json.loads(cfg.read_bytes())
    assert initial["owner"] == 0 and not initial["write"]
    cfg.write_text(json.dumps(dict(initial, owner=123, enabled=enabled, write=write)))
    baseline = cfg.read_bytes()
    for i in range(2):
        stage = lab / str(i)
        stage.mkdir()
        mm.stage_update(stage, "main", SRC, lab)
        mm.apply_update(stage, lab)
        mm.verify(folder)
        assert cfg.read_bytes() == baseline and not (lab / ".bk_mini.previous").exists()


def test_partial_download_no_change(lab, monkeypatch):
    folder, cfg = setup(lab)
    before = cfg.read_bytes()
    monkeypatch.setattr(mm, "download", lambda *a: b"incomplete")
    with pytest.raises(mm.SetupError):
        mm.provision("", 18529, lambda: None, lab)
    mm.verify(folder)
    assert cfg.read_bytes() == before


@pytest.mark.parametrize(
    "file", ["mini.js.gz", "mini.css.gz", "server.py", "index.html.gz"]
)
def test_missing_asset_recovery(lab, file):
    folder, cfg = setup(lab)
    (folder / file).unlink()
    with pytest.raises(mm.SetupError):
        mm.verify(folder)
    mm.provision("", 18529, lambda: None, lab)
    mm.verify(folder)


@pytest.mark.parametrize("existing", [True, False])
def test_activation_failure_and_recovery(lab, existing):
    if existing:
        folder, cfg = setup(lab)
        (folder / "mini.js.gz").write_bytes(b"previous")

    def fail():
        raise RuntimeError("startup")

    with pytest.raises(RuntimeError):
        mm.provision("https://mini.example", 18529, fail, lab)
    if existing:
        assert (folder / "mini.js.gz").read_bytes() == b"previous"
        folder.rename(lab / ".bk_mini.previous")
        mm.recover(lab)
        assert folder.exists() and cfg.exists()
    else:
        assert not (lab / "bk_mini.json").exists() and not (lab / mm.NAME).exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_foreign_files_and_unsafe_permissions_block(lab):
    folder, cfg = setup(lab)
    cfg.chmod(0o644)
    with pytest.raises(mm.SetupError, match="private"):
        mm.provision("", 18529, lambda: None, lab)
    cfg.chmod(0o600)
    other = folder / "other"
    other.write_text("untouched")
    with pytest.raises(mm.SetupError, match="unknown"):
        mm.provision("", 18529, lambda: None, lab)
    assert other.read_text() == "untouched"


@pytest.mark.parametrize("reason", ["memory", "storage", "port"])
def test_refusal_before_change(lab, monkeypatch, reason):
    def fail(*a):
        raise mm.SetupError(reason)

    monkeypatch.setattr(mm, "port_free" if reason == "port" else "resources", fail)
    with pytest.raises(mm.SetupError, match=reason):
        setup(lab)
    assert not list(lab.iterdir())


def test_manual_rollback_preserves_new_user_data(lab):
    assert "/opt/etc/bk_mini.json" in snapshots.MANAGED_PATHS
    assert "/opt/etc/bk_mini" in snapshots.MANAGED_PATHS
    data = lab / "key_pools.json"
    data.write_text("before")
    snapshot = str(lab / "snapshot")
    snapshots.backup_managed_state(snapshot, paths=[str(data)])
    data.write_text("new")
    snapshots.restore_managed_state(snapshot, paths=[str(data)], keep_user_data=True)
    assert data.read_text() == "new"
    snapshots.restore_managed_state(snapshot, paths=[str(data)])
    assert data.read_text() == "before"


def test_filters_include_visible_partial_service():
    bot, _, api = fixture()
    bot.keys = bot.keys[:2]
    bot._load_custom_checks = lambda: []
    bot._load_key_probe_cache = lambda: {
        bot._hash_key(bot.keys[1]): dict(tg_ok=False, yt_ok=True)
    }
    api.assignments = lambda: [
        dict(id="telegram", complete_protocols=[], partial_protocols=["vless"]),
        dict(id="youtube", complete_protocols=["vless"], partial_protocols=[]),
    ]
    assert api.pool("vless", {"filter": "fail"})["count"] == 1
    assert api.pool("vless", {"filter": "ok"})["count"] == 0


@pytest.mark.parametrize("n", [32, 33, 64, 65, 70])
def test_page_coverage(n):
    bot, _, api = fixture()
    records = [dict(id=str(i), name="Example", label="Example") for i in range(n)]
    bot._load_custom_checks = lambda: records
    bot._subscription_public_settings = lambda: {"vless": dict(sources=records)}
    for view in ("checks", "subscriptions"):
        pages = [api.snapshot(view, dict(offset=i)) for i in range(0, n, 25)]
        assert all(page["total"] == n for page in pages)
        assert len({v["id"] for page in pages for v in page["rows"]}) == n


def test_legacy_downgrade_and_installer_paths():
    import re

    update = (ROOT / "script.sh").read_text(encoding="utf8")
    clean = (ROOT / "bootstrap/install.sh").read_text(encoding="utf8")
    for text in (update, clean):
        assert (
            "mini_manager.py"
            in re.search('BOT_RUNTIME_MODULES="(.*?)"', text)[1].split()
        )
    assert update.index("Отмена понижения") < update.index(
        "write_cli_update_status update true 5 "
    )
    assert update.index('mini_manager.py" stage') < update.index(
        "prepare_application_for_update ||"
    )
    assert update.index("write_update_rollback_script\n") < update.index(
        'mini_manager.py" apply'
    )


def test_update_refuses_legacy_script_without_writing(monkeypatch):
    import entware_dns_runtime, repo_update, system_command_runtime as runtime

    monkeypatch.setattr(entware_dns_runtime, "prepare_entware_dns", lambda: "ok")
    monkeypatch.setattr(runtime, "ensure_legacy_bot_paths", lambda: "ok")
    monkeypatch.setattr(runtime, "_record_event", lambda *a, **kw: None)
    monkeypatch.setattr(
        repo_update, "download_repo_script", lambda *a, **kw: ("test", "old", "rev")
    )
    monkeypatch.setattr(
        repo_update, "write_script", lambda *a: pytest.fail("unexpected write")
    )
    code, text = runtime.run_script_action("-update", "sample", "project")
    assert code and "откат" in text
