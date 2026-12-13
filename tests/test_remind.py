"""Предупреждения перед отключением/включением света, без сети."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

from bot import health, main, power
from bot.config import TZ
from bot.db import DB, power_fields

DAY = "2026-12-04"
BY_DAY = {DAY: [["10:00", "12:00"]]}


def test_due_reminders_off_only():
    now = datetime(2026, 12, 4, 9, 35, tzinfo=TZ)
    [(key, kind, t)] = power.due_reminders(BY_DAY, now, 30)
    assert kind == "off" and t.hour == 10 and key.startswith("off|")
    now = datetime(2026, 12, 4, 11, 40, tzinfo=TZ)
    assert [k for _, k, _ in power.due_reminders(BY_DAY, now, 30)] == ["on"]
    assert power.due_reminders(BY_DAY, now, 30, on=False) == []      # только перед отключением
    assert health.next_reminder(BY_DAY, now, 30, on=False) is None
    early = datetime(2026, 12, 4, 11, 0, tzinfo=TZ)
    assert health.next_reminder(BY_DAY, early, 30) == datetime(2026, 12, 4, 11, 30, tzinfo=TZ)
    assert health.next_reminder(BY_DAY, early, 30, on=False) is None


def make_db(monkeypatch, queues: dict[str, list[str]], intervals: dict[tuple[str, str], list]):
    db = DB(":memory:")
    monkeypatch.setattr(main, "db", db, raising=False)
    db.ensure(5, "t")
    db.update(5, **power_fields(queues))
    for (src, q), iv in intervals.items():
        db.sched_put(src, q, DAY, iv)
    db.commit()
    return db


def test_same_time_queues_in_one_message(monkeypatch):
    iv = [["10:00", "12:00"]]
    db = make_db(monkeypatch, {"chernihiv": ["1.1", "3.2"]},
                 {("chernihiv", "1.1"): iv, ("chernihiv", "3.2"): iv})
    now = datetime(2026, 12, 4, 9, 31, tzinfo=TZ)
    [(kind, t, keys, tag)] = main.due_for(db.get(5), now)
    assert kind == "off" and len(keys) == 2
    assert "1.1, 3.2" in tag
    for k in keys:
        db.mark_sent(5, k, DAY)
    assert main.due_for(db.get(5), now) == []                        # не повторяется


def test_different_times_and_oblasts(monkeypatch):
    db = make_db(monkeypatch, {"chernihiv": ["1.1"], "kyiv": ["3.2", "4.1"]},
                 {("chernihiv", "1.1"): [["10:00", "12:00"]],
                  ("kyiv", "3.2"): [["10:00", "11:00"]],
                  ("kyiv", "4.1"): [["10:15", "11:00"]]})
    sub = db.get(5)
    now = datetime(2026, 12, 4, 9, 50, tzinfo=TZ)
    res = main.due_for(sub, now)
    assert [(k, f"{t:%H:%M}") for k, t, _, _ in res] == [("off", "10:00"), ("off", "10:15")]
    tag = res[0][3]
    assert "черга 1.1" in tag and "3.2" in tag and ";" in tag      # обе области в одной подписи
    assert "4.1" in res[1][3] and "3.2" not in res[1][3]


def test_static_kherson_not_counted_as_queue(monkeypatch):
    """Довідковий Херсон рядом с одной настоящей очередью: напоминание как у одной очереди —
    без подписи и с прежним ключом sent (иначе после добавления Херсона пришёл бы повтор)."""
    iv = [["10:00", "12:00"]]
    db = make_db(monkeypatch, {"chernihiv": ["1.1"], "kherson": ["1.1"]},
                 {("chernihiv", "1.1"): iv, ("kherson", "1.1"): iv})
    now = datetime(2026, 12, 4, 9, 31, tzinfo=TZ)
    [(kind, t, keys, tag)] = main.due_for(db.get(5), now)
    assert kind == "off" and tag == "" and keys == [f"off|{t.isoformat()}"]


def test_remind_on_toggle(monkeypatch):
    db = make_db(monkeypatch, {"chernihiv": ["1.1"]}, {})
    answers, edits = [], []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_text(text, reply_markup=None):
        edits.append(text)
    c = SimpleNamespace(data="rm:on", from_user=SimpleNamespace(id=7), answer=answer,
                        message=SimpleNamespace(chat=SimpleNamespace(id=5, type="private"),
                                                edit_text=edit_text))
    asyncio.run(main.cb_remind(c))
    assert db.get(5).remind_on == 0 and edits
    assert "тільки перед відключенням" in main.describe(db.get(5))
    asyncio.run(main.cb_remind(c))
    assert db.get(5).remind_on == 1
