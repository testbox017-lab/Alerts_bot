import os
import shutil
import sqlite3
import subprocess
import time
from types import SimpleNamespace

from tools import offsite_backup as ob


def make_db(path, subs=True):
    c = sqlite3.connect(path)
    if subs:
        c.execute("CREATE TABLE subs (chat_id INTEGER)")
        c.execute("INSERT INTO subs VALUES (1)")
    else:
        c.execute("CREATE TABLE other (x)")
    c.commit()
    c.close()


def test_check_db_ok_corrupt_and_wrong(tmp_path):
    good = tmp_path / "bot-2026-12-01.db"
    make_db(good)
    assert ob.check_db(good) is None
    wrong = tmp_path / "bot-2026-12-02.db"
    make_db(wrong, subs=False)
    assert "subs" in ob.check_db(wrong)
    bad = tmp_path / "bot-2026-12-03.db"
    bad.write_bytes(b"not a database at all" * 100)
    assert ob.check_db(bad)


def test_prune_keeps_newest_by_name(tmp_path):
    for d in range(1, 6):
        (tmp_path / f"bot-2026-12-0{d}.db").write_bytes(b"x")
    (tmp_path / "other.txt").write_text("keep me")
    removed = ob.prune(tmp_path, 2)
    assert [p.name for p in removed] == ["bot-2026-12-01.db", "bot-2026-12-02.db", "bot-2026-12-03.db"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "bot-2026-12-04.db", "bot-2026-12-05.db", "other.txt"]


def test_freshness(tmp_path):
    assert ob.freshness(tmp_path, 30) == "копий нет"
    f = tmp_path / "bot-2026-12-04.db"
    f.write_bytes(b"x")
    now = time.time()
    os.utime(f, (now - 10 * 3600, now - 10 * 3600))
    assert ob.freshness(tmp_path, 30, now) is None
    os.utime(f, (now - 50 * 3600, now - 50 * 3600))
    assert "50 ч" in ob.freshness(tmp_path, 30, now)


def test_rsync_cmd_only_backups():
    cmd = ob.rsync_cmd("root@ovh", "/root/.ssh/k", ob.Path("/b"), 2222)
    assert cmd[0] == "rsync" and cmd[-2:] == ["root@ovh:", "/b/"]
    assert "--include" in cmd and "bot-*.db" in cmd and cmd[cmd.index("--exclude") + 1] == "*"
    ssh = cmd[cmd.index("-e") + 1]
    assert "-i /root/.ssh/k" in ssh and "-p 2222" in ssh and "BatchMode=yes" in ssh


def fake_rsync(remote):
    """Подмена subprocess.run: «rsync» копирует bot-*.db из локальной папки remote."""
    def run(cmd, **kw):
        dest = ob.Path(cmd[-1])
        for f in remote.glob("bot-*.db"):
            if not (dest / f.name).exists() or (dest / f.name).read_bytes() != f.read_bytes():
                shutil.copy2(f, dest / f.name)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return run


def args(dest, **kw):
    return SimpleNamespace(host="h", key=None, port=None, dest=str(dest), keep=3, max_age=30, **kw)


def test_run_copies_checks_and_rotates(tmp_path, monkeypatch):
    remote, dest = tmp_path / "ovh", tmp_path / "copies"
    remote.mkdir()
    for d in range(1, 5):
        make_db(remote / f"bot-2026-12-0{d}.db")
    monkeypatch.setattr(ob.subprocess, "run", fake_rsync(remote))
    ok, text = ob.run(args(dest))
    assert ok, text
    assert sorted(p.name for p in dest.iterdir()) == [
        "bot-2026-12-02.db", "bot-2026-12-03.db", "bot-2026-12-04.db"]
    # повторный запуск: rsync снова принесёт 01, ротация опять уберёт — ошибок нет
    ok, text = ob.run(args(dest))
    assert ok and "всего копий: 3" in text


def test_run_reports_broken_copy_and_rsync_error(tmp_path, monkeypatch):
    remote, dest = tmp_path / "ovh", tmp_path / "copies"
    remote.mkdir()
    (remote / "bot-2026-12-04.db").write_bytes(b"garbage" * 500)
    monkeypatch.setattr(ob.subprocess, "run", fake_rsync(remote))
    ok, text = ob.run(args(dest))
    assert not ok and "bot-2026-12-04.db" in text

    monkeypatch.setattr(ob.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 255, "", "ssh: connect to host h port 22: Connection refused"))
    ok, text = ob.run(args(tmp_path / "empty"))
    assert not ok and "rsync 255" in text and "копий нет" in text


def test_main_pings_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(ob.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 255, "", "refused"))
    sent = []
    monkeypatch.setattr(ob, "ping", lambda url, ok, text: sent.append((url, ok)))
    assert ob.main(["--host", "h", "--dest", str(tmp_path / "c"), "--ping", "https://hc/x"]) == 1
    assert sent == [("https://hc/x", False)]
