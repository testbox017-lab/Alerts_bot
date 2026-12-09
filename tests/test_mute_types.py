"""Отключение уведомлений по типам тревог (⚙ → 🏷 Типи тривог), без сети."""

import asyncio
import sqlite3
import time

from bot import alerts, main
from bot.db import DB
from tests.test_power_ui import FakeCb
from tests.test_review_fixes import OD, hromada, run_alerts_loop, subscribed_db


def test_is_muted():
    a = {"alert_type": "artillery_shelling"}
    assert alerts.is_muted(a, {"artillery_shelling"})
    assert alerts.is_muted(a, "urban_fights,artillery_shelling")
    assert not alerts.is_muted(a, None)
    assert not alerts.is_muted({"alert_type": "air_raid"}, "artillery_shelling")
    assert not alerts.is_muted({"alert_type": "info"}, "info")   # неизвестный тип не глушится


def test_old_db_gets_mute_column(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE subs (chat_id INTEGER PRIMARY KEY, title TEXT, oblast TEXT, raion TEXT,"
              " power TEXT, queue TEXT, remind INTEGER NOT NULL DEFAULT 30)")
    c.execute("INSERT INTO subs (chat_id) VALUES (5)")
    c.commit()
    c.close()
    sub = DB(path).get(5)
    assert sub.mute is None and sub.muted == set()


def test_muted_type_not_sent_start_and_clear(monkeypatch):
    db = subscribed_db()
    db.update(1, mute="artillery_shelling")
    db.alerts_sync({}, time.time() - 60)
    art = dict(hromada(OD), alert_type="artillery_shelling")
    air = hromada(OD)
    cur = {alerts.alert_key(a): a for a in (art, air)}
    sent = run_alerts_loop(monkeypatch, db, cur)
    assert len(sent) == 1 and "Повітряна" in sent[0][1]

    db2 = subscribed_db()
    db2.update(1, mute="artillery_shelling")
    db2.alerts_sync(cur, time.time() - 60)
    sent = run_alerts_loop(monkeypatch, db2, {})          # оба отбоя, приходит один
    assert len(sent) == 1


def test_types_buttons_toggle(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=OD)
    c = FakeCb("set:ty")
    asyncio.run(main.cb_set(c))
    assert ("✅ Загроза артобстрілу", "ty:artillery_shelling") in c.buttons()

    c = FakeCb("ty:artillery_shelling")
    asyncio.run(main.cb_types(c))
    assert main.db.get(1).mute == "artillery_shelling"
    assert ("🔕 Загроза артобстрілу", "ty:artillery_shelling") in c.buttons()
    assert "Без сповіщень: Загроза артобстрілу" in main.describe(main.db.get(1))

    asyncio.run(main.cb_types(FakeCb("ty:artillery_shelling")))
    assert main.db.get(1).mute is None
    asyncio.run(main.cb_types(FakeCb("ty:bogus")))
    assert main.db.get(1).mute is None

    c = FakeCb("ty:done")
    asyncio.run(main.cb_types(c))
    assert ("🏷 Типи тривог", "set:ty") in c.buttons()
