#!/usr/bin/env python3
"""Копия бэкапов базы бота на другой сервер (Hetzner) — запускается там по cron.

Схема «забирает сам»: Hetzner по SSH читает data/backups с рабочего сервера (OVH)
через rsync. Ключ на OVH ограничен `rrsync -ro` одной папкой бэкапов, так что с ним
нельзя ни войти в shell, ни что-то изменить, а взлом OVH не даёт доступа к копиям
на Hetzner (на Hetzner ключа от него нет).

Что делает за запуск:
1. rsync копирует новые bot-ГГГГ-ММ-ДД.db (без --delete: удалённые на OVH копии здесь остаются);
2. проверяет каждую новую/изменённую копию: открывается, `PRAGMA integrity_check` = ok, есть таблица subs;
3. оставляет --keep самых свежих копий (по имени = по дате);
4. проверяет, что самая свежая копия не старше --max-age часов (иначе бот перестал делать бэкапы);
5. по желанию шлёт сигнал на healthchecks.io (--ping URL; при ошибке — URL/fail с текстом).

Только стандартная библиотека Python 3 и системный rsync — ставить репозиторий на Hetzner не нужно,
достаточно этого файла. Установка — в README («Копия на другом сервере»).
"""

import argparse
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PATTERN = "bot-*.db"


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    """Имя → (размер, mtime) для копий в папке: по нему видно, что изменил rsync."""
    return {p.name: (p.stat().st_size, int(p.stat().st_mtime)) for p in folder.glob(PATTERN)}


def changed(before: dict, after: dict) -> list[str]:
    """Имена новых или изменённых копий."""
    return sorted(n for n, v in after.items() if before.get(n) != v)


def check_db(path: Path) -> str | None:
    """None, если копия целая; иначе текст проблемы."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            res = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if res != "ok":
                return f"{path.name}: integrity_check: {res}"
            if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subs'").fetchone():
                return f"{path.name}: нет таблицы subs"
        finally:
            conn.close()
    except sqlite3.Error as e:
        return f"{path.name}: {e}"
    return None


def prune(folder: Path, keep: int) -> list[Path]:
    """Удаляет старые копии, оставляя keep самых свежих (по имени = по дате)."""
    files = sorted(folder.glob(PATTERN))
    old = files[:-keep] if keep > 0 else []
    for f in old:
        f.unlink(missing_ok=True)
    return old


def freshness(folder: Path, max_age_hours: float, now: float | None = None) -> str | None:
    """None, если самая свежая копия моложе max_age_hours; иначе текст проблемы."""
    files = list(folder.glob(PATTERN))
    if not files:
        return "копий нет"
    newest = max(files, key=lambda p: p.stat().st_mtime)
    age = ((now if now is not None else time.time()) - newest.stat().st_mtime) / 3600
    if age > max_age_hours:
        return f"самая свежая копия {newest.name} старше {max_age_hours:g} ч ({age:.0f} ч)"
    return None


def rsync_cmd(host: str, key: str | None, dest: Path, port: int | None = None) -> list[str]:
    """Команда rsync: только bot-*.db из корня, который задаёт rrsync на стороне OVH."""
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]
    if key:
        ssh += ["-i", key, "-o", "IdentitiesOnly=yes"]
    if port:
        ssh += ["-p", str(port)]
    return ["rsync", "-a", "--timeout=120", "-e", " ".join(ssh),
            "--include", PATTERN, "--exclude", "*", f"{host}:", f"{dest}/"]


def ping(url: str | None, ok: bool, text: str) -> None:
    if not url:
        return
    try:
        req = urllib.request.Request(url if ok else url.rstrip("/") + "/fail",
                                     data=text.encode()[:10000], method="POST")
        urllib.request.urlopen(req, timeout=15).close()
    except Exception as e:  # сигнал не дошёл — сама копия от этого не хуже
        print(f"healthcheck: {e}", file=sys.stderr)


def run(args) -> tuple[bool, str]:
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)  # в копиях id чатов — посторонним читать незачем
    problems = []
    before = snapshot(dest)
    r = subprocess.run(rsync_cmd(args.host, args.key, dest, args.port),
                       capture_output=True, text=True)
    if r.returncode != 0:
        problems.append(f"rsync {r.returncode}: {(r.stderr or r.stdout).strip()[-500:]}")
    new = changed(before, snapshot(dest))
    for name in new:
        err = check_db(dest / name)
        if err:
            problems.append(err)
    removed = prune(dest, args.keep)
    err = freshness(dest, args.max_age)
    if err:
        problems.append(err)
    total = len(list(dest.glob(PATTERN)))
    text = (f"новых/изменённых: {len(new)}, удалено старых: {len(removed)}, всего копий: {total}"
            + ("".join(f"\nОШИБКА: {p}" for p in problems)))
    return not problems, text


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Забрать бэкапы базы alerts_bot с рабочего сервера")
    p.add_argument("--host", required=True, help="user@host рабочего сервера (OVH)")
    p.add_argument("--key", help="путь к SSH-ключу для этого копирования")
    p.add_argument("--port", type=int, help="SSH-порт, если не 22")
    p.add_argument("--dest", required=True, help="папка для копий на этом сервере")
    p.add_argument("--keep", type=int, default=30, help="сколько копий хранить (30)")
    p.add_argument("--max-age", type=float, default=30,
                   help="ошибка, если самая свежая копия старше стольких часов (30)")
    p.add_argument("--ping", help="адрес проверки healthchecks.io (по желанию)")
    args = p.parse_args(argv)
    ok, text = run(args)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {'OK' if ok else 'FAIL'} {text}", flush=True)
    ping(args.ping, ok, text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
