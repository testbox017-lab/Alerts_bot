"""Проверки «контрактов» без сети: тексты i18n, вызываемые из кода, миграция базы
с самой старой схемы, сетевые обёртки источников на фейковой сессии.

Нужны прежде всего для main.py: большая часть его веток не покрыта тестами,
и опечатка в ключе текста или лишний {параметр} всплыли бы только на сервере.
"""

import ast
import asyncio
import importlib
import pkgutil
import re
import sqlite3
from pathlib import Path

import pytest

import bot
from bot import alerts, config, i18n, power, ukrainealarm
from bot.db import DB, SUB_COLS

BOT_DIR = Path(bot.__file__).parent
CH = "Чернігівська область"


# ---------- все модули импортируются ----------

@pytest.mark.parametrize("name", sorted(m.name for m in pkgutil.iter_modules([str(BOT_DIR)])
                                         if m.name != "__main__"))  # __main__ запускает бота
def test_every_module_imports(name):
    importlib.import_module(f"bot.{name}")


# ---------- ключи i18n, которые использует код ----------

def _text_calls():
    """(файл:строка, ключ, имена именованных аргументов или None при **kw) для каждого
    вызова t(lang, "ключ", ...), T(...), i18n.t(...) и i18n.variants("ключ") в bot/."""
    for path in sorted(BOT_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            pos = {"t": 1, "T": 1, "variants": 0}.get(name)
            if pos is None or len(node.args) <= pos:
                continue
            arg = node.args[pos]
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                continue
            kws = None if any(k.arg is None for k in node.keywords) else {k.arg for k in node.keywords}
            yield f"{path.name}:{node.lineno}", arg.value, kws


def test_code_uses_only_existing_text_keys():
    calls = list(_text_calls())
    assert len(calls) > 100, "поиск вызовов t()/T() сломался"
    missing = [f"{where} {key}" for where, key, _ in calls if key not in i18n.UK]
    assert not missing, "нет таких ключей в i18n.UK:\n" + "\n".join(missing)


def test_text_calls_pass_all_placeholders():
    """t(lang, key, a=1) без нужного {b} в тексте падает KeyError прямо у пользователя."""
    bad = []
    for where, key, kws in _text_calls():
        if kws is None or key not in i18n.UK:
            continue
        need = set(re.findall(r"{(\w+)}", i18n.UK[key]))
        if kws and need - kws:            # без аргументов .format не вызывается — {..} печатается как есть
            bad.append(f"{where} {key}: нет {sorted(need - kws)}")
    assert not bad, "\n".join(bad)


def test_every_text_formats():
    """Каждый текст форматируется своими же параметрами (нет «{» без пары и т.п.)."""
    for lang, texts in i18n.TEXTS.items():
        for key, s in texts.items():
            kw = {p: "x" for p in re.findall(r"{(\w+)}", s)}
            if kw:
                i18n.t(lang, key, **kw)


# ---------- миграция базы с самой первой схемы ----------

def _oldest_db(path):
    c = sqlite3.connect(path)   # схема PR #1: без summary/quiet/lang, очереди без поставщика
    c.executescript("""
        CREATE TABLE subs (chat_id INTEGER PRIMARY KEY, title TEXT, oblast TEXT, raion TEXT,
                           power TEXT, queue TEXT, remind INTEGER NOT NULL DEFAULT 30);
        CREATE TABLE overrides (chat_id INTEGER NOT NULL, day TEXT NOT NULL, intervals TEXT NOT NULL,
                                PRIMARY KEY (chat_id, day));
        CREATE TABLE sched (power TEXT NOT NULL, queue TEXT NOT NULL, day TEXT NOT NULL,
                            intervals TEXT NOT NULL, PRIMARY KEY (power, queue, day));
        CREATE TABLE sent (chat_id INTEGER NOT NULL, key TEXT NOT NULL, day TEXT NOT NULL,
                           PRIMARY KEY (chat_id, key));
    """)
    c.execute("INSERT INTO subs VALUES (1, 'Я', ?, 'Бахмацька', 'chernihiv', '1.1,3.2', 15)", (CH,))
    c.execute("INSERT INTO subs VALUES (2, 'Група', 'Київська область', NULL, NULL, NULL, 30)")
    c.execute("INSERT INTO overrides VALUES (1, '2026-11-20', '[[\"10:00\", \"12:00\"]]')")
    c.execute("INSERT INTO sent VALUES (1, '1.1|2026-11-20|off|10:00', '2026-11-20')")
    c.commit()
    c.close()


def test_migration_from_oldest_schema_keeps_data_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_SUMMARY", "07:00")
    path = tmp_path / "bot.db"
    _oldest_db(path)
    db = DB(path)
    cols = {r[1] for r in db.c.execute("PRAGMA table_info(subs)")}
    assert set(SUB_COLS.split(",")) <= cols
    tables = {r[0] for r in db.c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"settings", "alert_log"} <= tables

    me = db.get(1)
    assert (me.oblast, me.raion, me.remind) == (CH, "Бахмацька", 15)
    assert me.queue == "chernihiv:1.1,chernihiv:3.2"
    assert me.power_queues == {"chernihiv": ["1.1", "3.2"]}
    assert me.summary == "07:00" and me.quiet is None and me.lang is None
    assert db.get(2).power_queues == {}
    assert db.overrides(1) == {"2026-11-20": [["10:00", "12:00"]]}
    assert db.was_sent(1, "1.1|2026-11-20|off|10:00")   # ключи напоминаний прежние — без повторов
    db.update(1, summary=None, lang="ru")
    db.c.close()

    db2 = DB(path)                                   # второй запуск ничего не портит
    me = db2.get(1)
    assert me.queue == "chernihiv:1.1,chernihiv:3.2"
    assert me.summary is None and me.lang == "ru"
    assert len(db2.all()) == 2
    db2.c.close()


# ---------- сетевые обёртки на фейковой aiohttp-сессии ----------

class _Resp:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    async def json(self, content_type=None):
        return self.data

    async def text(self):
        import json
        return json.dumps(self.data)

    async def read(self):
        return b""


class FakeSession:
    """routes: {подстрока URL: данные или код ошибки (int)}. Запоминает запросы."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        for part, data in self.routes.items():
            if part in url:
                return _Resp(None, data) if isinstance(data, int) else _Resp(data)
        return _Resp(None, 404)


def test_alertsinua_fetch_uses_bearer_and_keys(monkeypatch):
    monkeypatch.setattr(config, "ALERTS_TOKEN", "tok")
    a = {"location_title": CH, "location_type": "oblast", "location_oblast": CH, "alert_type": "air_raid"}
    s = FakeSession({"alerts.in.ua": {"alerts": [a]}})
    res = asyncio.run(alerts.fetch_alertsinua(s))
    assert res == {alerts.alert_key(a): a}
    assert s.calls[0][1]["Authorization"] == "Bearer tok"


TREE = {"states": [{"regionId": "25", "regionName": CH, "regionType": "State", "regionChildIds": []}]}
ACTIVE = [{"regionId": "25", "regionType": "State",
           "activeAlerts": [{"regionId": "25", "regionType": "State", "type": "AIR"}]}]


@pytest.fixture
def fresh_regions(monkeypatch):
    monkeypatch.setattr(ukrainealarm, "_regions", {})
    monkeypatch.setattr(ukrainealarm, "_regions_at", 0.0)


def test_ukrainealarm_regions_from_mirror_alerts_with_key(fresh_regions):
    s = FakeSession({"siren.pp.ua/api/v3/regions": TREE, "api.ukrainealarm.com/api/v3/alerts": ACTIVE})
    res = asyncio.run(ukrainealarm.fetch_active(s, "key"))
    assert list(res) == ["25|air_raid"] and res["25|air_raid"]["location_oblast"] == CH
    urls = [u for u, _ in s.calls]
    assert urls[0].startswith(ukrainealarm.MIRROR_URL)      # справочник — без ключа
    assert urls[1].startswith(ukrainealarm.OFFICIAL_URL)
    assert s.calls[0][1] == {} and s.calls[1][1] == {"Authorization": "key"}


def test_ukrainealarm_keeps_old_regions_if_refresh_fails(fresh_regions, monkeypatch):
    monkeypatch.setattr(ukrainealarm, "_regions", ukrainealarm.parse_regions(TREE))
    s = FakeSession({"/regions": 500, "siren.pp.ua/api/v3/alerts": ACTIVE})
    assert list(asyncio.run(ukrainealarm.fetch_active(s, ""))) == ["25|air_raid"]


def test_ukrainealarm_no_regions_at_all_raises(fresh_regions):
    with pytest.raises(RuntimeError):
        asyncio.run(ukrainealarm.fetch_active(FakeSession({"/regions": 500}), ""))


def test_power_fetch_source_dispatch():
    koly = {"updatedAt": "2026-12-04T10:00:00Z", "fetchedAt": "2026-12-04T10:05:00Z",
            "days": [{"date": "2026-12-04", "groups": {"1.1": [{"from": "08:00", "to": "10:00", "type": "off"}]}}]}
    data, upd, fetched = asyncio.run(power.fetch_source(FakeSession({"koly": koly}), "koly:sumy"))
    assert data["1.1"]["2026-12-04"] == [["08:00", "10:00"]]
    assert upd == "04.12.2026 12:00" and fetched.isoformat() == "2026-12-04T10:05:00+00:00"

    line = "1" * 16 + "0" * 4 + "1" * 28                      # 08:00–10:00 без света
    sv = {"updated": "2026-12-04T10:00:00Z", "checked": "2026-12-04T10:30:00Z",
          "days": {"2026-12-04": {"1": line}}}
    data, _, checked = asyncio.run(power.fetch_source(FakeSession({"svitlyachok": sv}), "svitlyachok:chernivtsi"))
    assert data["1"]["2026-12-04"] == [["08:00", "10:00"]] and checked.minute == 30

    with pytest.raises(RuntimeError):
        asyncio.run(power.fetch_source(FakeSession({}), "https://example.invalid/x.json"))
