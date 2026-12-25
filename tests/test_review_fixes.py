"""Исправления по итогам проверки кода (декабрь 2026), без сети."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from bot import alerts, main, power, sender, ukrainealarm
from bot.db import DB

OD, KH = "Одеська область", "Херсонська область"


def hromada(oblast, title="Іванівська територіальна громада"):
    return {"location_title": title, "location_oblast": oblast,
            "location_type": "hromada", "alert_type": "air_raid"}


# ---------- ключ тревоги ----------
def test_same_hromada_name_in_two_oblasts_not_merged():
    a, b = hromada(OD), hromada(KH)
    assert alerts.alert_key(a) != alerts.alert_key(b)
    # одинаковый для разных источников (апострофы, пробелы)
    c = dict(a, location_title="Іванівська  територіальна громада")
    assert alerts.alert_key(a) == alerts.alert_key(c)


def test_rekey_open_alerts_keeps_alert_open():
    db = DB(":memory:")
    a = hromada(OD)
    db.alerts_sync({"старий|ключ": a}, 100)
    db.rekey_open_alerts(alerts.alert_key)
    assert list(db.open_alerts()) == [alerts.alert_key(a)]
    db.alerts_sync({alerts.alert_key(a): a}, 200)          # та же тревога — не новая запись
    assert len(db.alert_rows(0)) == 1


# ---------- тревоги после перезапуска ----------
class Stop(Exception):
    pass


def run_alerts_loop(monkeypatch, db, current, polls=None):
    """polls — сколько опросов; пустой список бот принимает только со второго раза."""
    monkeypatch.setattr(main, "db", db, raising=False)
    sent = []

    async def fetch():
        return current

    async def noop():
        return None

    def fake_send(items):
        sent.extend(items)
        return noop()

    left = [polls or (1 if current else 2)]

    async def stop(_):
        left[0] -= 1
        if not left[0]:
            raise Stop

    monkeypatch.setattr(main, "fetch_alerts", fetch)
    monkeypatch.setattr(main, "_send_alerts", fake_send)
    monkeypatch.setattr(main.asyncio, "sleep", stop)
    with pytest.raises(Stop):
        asyncio.run(main.alerts_loop())
    return sent


def subscribed_db(oblast=OD):
    db = DB(":memory:")
    db.ensure(1, "t")
    db.update(1, oblast=oblast)
    return db


def test_alert_during_restart_is_announced(monkeypatch):
    db = subscribed_db()
    db.alerts_sync({}, time.time() - 60)                    # минуту назад тревог не было
    a = hromada(OD)
    sent = run_alerts_loop(monkeypatch, db, {alerts.alert_key(a): a})
    assert len(sent) == 1 and "Іванівська" in sent[0][1]


def test_clear_during_restart_is_announced(monkeypatch):
    db = subscribed_db()
    a = hromada(OD)
    db.alerts_sync({alerts.alert_key(a): a}, time.time() - 60)
    assert run_alerts_loop(monkeypatch, db, {}, polls=1) == []   # пустой список — ждём подтверждения
    sent = run_alerts_loop(monkeypatch, db, {})
    assert len(sent) == 1 and sent[0][1].startswith("✅")
    assert "\n⏱ Тривала 1 хв · тривога №1 за добу" in sent[0][1]   # длительность из alert_log


def test_no_old_clears_after_long_downtime(monkeypatch):
    db = subscribed_db()
    a = hromada(OD)
    db.alerts_sync({alerts.alert_key(a): a}, time.time() - 3 * 3600)
    assert run_alerts_loop(monkeypatch, db, {}) == []


# ---------- графики: кнопки не съедают уведомление «графік оновлено» ----------
def test_ui_refresh_does_not_hide_schedule_update(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    day = main.today()
    data = {"v": {"1.1": {day: [["08:00", "10:00"]]}}}

    async def fake_fetch(session, url):
        return data["v"], "", None
    monkeypatch.setattr(power, "fetch_source", fake_fetch)
    monkeypatch.setattr(main, "http", None, raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, power="chernihiv", queue="chernihiv:1.1")
    asyncio.run(main.refresh_source("chernihiv"))           # первая загрузка
    data["v"] = {"1.1": {day: [["12:00", "14:00"]]}}
    asyncio.run(main.source_queues("chernihiv"))           # кто-то открыл выбор очередей
    assert main.db.sched_get("chernihiv", "1.1")[day] == [["08:00", "10:00"]]
    assert asyncio.run(main.refresh_source("chernihiv")) == {"1.1": [day]}


# ---------- /svet завтра без интервалов ----------
class FakeMsg:
    def __init__(self, chat_type="private", sender_chat=None, user_id=7):
        self.chat = SimpleNamespace(id=1, type=chat_type, title="g", full_name="g")
        self.from_user = SimpleNamespace(id=user_id)
        self.sender_chat = sender_chat
        self.sent = []

    async def answer(self, text, **kw):
        self.sent.append(text)


def test_svet_tomorrow_without_intervals_keeps_schedule(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    m = FakeMsg()
    asyncio.run(main.cmd_svet(m, SimpleNamespace(args="завтра")))
    assert main.db.overrides(1) == {}                      # раньше: «завтра без відключень»


# ---------- длинные сообщения ----------
def test_split_text():
    assert sender.split_text("short") == ["short"]
    lines = [f"🚨 громада {i:03d}" + "x" * 50 for i in range(200)]
    parts = sender.split_text("\n".join(lines), 1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "\n".join(parts).split("\n") == lines
    assert sender.split_text("a" * 2500, 1000) == ["a" * 1000, "a" * 1000, "a" * 500]


def test_send_splits_long_message(monkeypatch):
    got = []

    class Bot:
        async def send_message(self, chat_id, text, **kw):
            got.append(text)
    monkeypatch.setattr(main, "bot", Bot(), raising=False)
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    asyncio.run(main.send(1, "\n".join("x" * 100 for _ in range(100))))
    assert len(got) == 3 and all(len(t) <= sender.TG_LIMIT for t in got)


# ---------- права в группах ----------
def test_anonymous_group_admin_passes_guard(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)

    class Bot:
        async def get_chat_member(self, chat_id, user_id):
            return SimpleNamespace(status="member")   # GroupAnonymousBot — не админ
    monkeypatch.setattr(main, "bot", Bot(), raising=False)
    anon = FakeMsg("supergroup", sender_chat=SimpleNamespace(id=1), user_id=1087968824)
    assert asyncio.run(main.guard(anon))
    plain = FakeMsg("supergroup")
    assert not asyncio.run(main.guard(plain))


def test_old_settings_button_after_stop(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_text(*a, **kw):
        raise AssertionError("нечего показывать")
    c = SimpleNamespace(data="rm:30", from_user=SimpleNamespace(id=7), answer=answer,
                        message=SimpleNamespace(chat=SimpleNamespace(id=5, type="private"),
                                                edit_text=edit_text))
    asyncio.run(main.cb_remind(c))                          # раньше AttributeError
    assert answers and answers[0]


# ---------- ukrainealarm: справочник с зеркала ----------
class FakeResp:
    def __init__(self, data):
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    async def json(self, content_type=None):
        return self.data


def test_keyed_fetch_takes_regions_from_mirror(monkeypatch):
    urls = []

    class Session:
        def get(self, url, headers=None, timeout=None):
            urls.append((url, bool(headers)))
            return FakeResp({"states": [{"regionId": "1", "regionType": "State", "regionName": OD}]} if url.endswith("/regions") else [])
    monkeypatch.setattr(ukrainealarm, "_regions", {})
    asyncio.run(ukrainealarm.fetch_active(Session(), "KEY"))
    assert urls == [(ukrainealarm.MIRROR_URL + "/regions", False),
                    (ukrainealarm.OFFICIAL_URL + "/alerts", True)]
