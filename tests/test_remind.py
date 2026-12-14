"""Предупреждения перед отключением/включением света, без сети."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

from bot import health, main, power
from bot.config import TZ
from bot.db import DB, power_fields

DAY = "2026-12-04"
BY_DAY = {DAY: [["10:00", "12:00"]]}


def test_due_reminders_separate_leads():
    now = datetime(2026, 12, 4, 9, 35, tzinfo=TZ)
    [(key, kind, t)] = power.due_reminders(BY_DAY, now, 30)
    assert kind == "off" and t.hour == 10 and key.startswith("off|")
    now = datetime(2026, 12, 4, 11, 40, tzinfo=TZ)
    assert [k for _, k, _ in power.due_reminders(BY_DAY, now, 30)] == ["on"]   # None — как перед отключением
    assert power.due_reminders(BY_DAY, now, 30, 0) == []          # перед включением не предупреждать
    assert power.due_reminders(BY_DAY, now, 30, 15) == []         # 20 мин до включения > 15
    assert [k for _, k, _ in power.due_reminders(BY_DAY, now, 0, 60)] == ["on"]   # только включение
    assert power.due_reminders(BY_DAY, datetime(2026, 12, 4, 9, 35, tzinfo=TZ), 0, 60) == []
    assert health.next_reminder(BY_DAY, now, 30, 0) is None
    early = datetime(2026, 12, 4, 11, 0, tzinfo=TZ)
    assert health.next_reminder(BY_DAY, early, 30) == datetime(2026, 12, 4, 11, 30, tzinfo=TZ)
    assert health.next_reminder(BY_DAY, early, 30, 0) is None
    assert health.next_reminder(BY_DAY, early, 30, 10) == datetime(2026, 12, 4, 11, 50, tzinfo=TZ)
    assert health.next_reminder(BY_DAY, datetime(2026, 12, 4, 9, 0, tzinfo=TZ), 0, 10) == \
        datetime(2026, 12, 4, 11, 50, tzinfo=TZ)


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


def fake_cb(data: str):
    answers, edits = [], []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_text(text, reply_markup=None):
        edits.append((text, reply_markup))
    c = SimpleNamespace(data=data, from_user=SimpleNamespace(id=7), answer=answer,
                        message=SimpleNamespace(chat=SimpleNamespace(id=5, type="private"),
                                                edit_text=edit_text))
    return c, answers, edits


def cb_data(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_remind_two_submenus(monkeypatch):
    db = make_db(monkeypatch, {"chernihiv": ["1.1"]}, {})
    assert (db.get(5).remind, db.get(5).remind_back) == (30, 30)      # новый чат: оба по умолчанию
    c, _, edits = fake_cb("rm:h")
    asyncio.run(main.cb_remind(c))
    text, markup = edits[-1]
    assert "Перед відключенням: за 30 хв" in text and "Перед включенням: за 30 хв" in text
    assert cb_data(markup) == ["rm:o", "rm:u", "rm:b"]
    c, _, edits = fake_cb("rm:u")                                    # подменю «перед включенням»
    asyncio.run(main.cb_remind(c))
    text, markup = edits[-1]
    assert "дадуть" in text and "rm:u:15" in cb_data(markup) and "rm:h" in cb_data(markup)
    c, answers, edits = fake_cb("rm:u:15")
    asyncio.run(main.cb_remind(c))
    assert (db.get(5).remind, db.get(5).remind_up) == (30, 15)
    assert "за 15 хв" in answers[-1] and "Перед включенням: за 15 хв" in edits[-1][0]
    c, _, _ = fake_cb("rm:o:0")                                      # перед отключением — выключить
    asyncio.run(main.cb_remind(c))
    sub = db.get(5)
    assert (sub.remind, sub.remind_back) == (0, 15)
    assert "перед відключенням — вимкнено, перед включенням — за 15 хв" in main.describe(sub)
    c, _, _ = fake_cb("rm:u:0")
    asyncio.run(main.cb_remind(c))
    assert "Нагадування вимкнено" in main.describe(db.get(5))


def test_remind_only_on_is_sent(monkeypatch):
    db = make_db(monkeypatch, {"chernihiv": ["1.1"]}, {("chernihiv", "1.1"): [["10:00", "12:00"]]})
    db.update(5, remind=0, remind_up=20)
    assert main.due_for(db.get(5), datetime(2026, 12, 4, 9, 50, tzinfo=TZ)) == []
    [(kind, t, _, _)] = main.due_for(db.get(5), datetime(2026, 12, 4, 11, 45, tzinfo=TZ))
    assert kind == "on" and t.hour == 12


def test_old_buttons_still_work(monkeypatch):
    db = make_db(monkeypatch, {"chernihiv": ["1.1"]}, {})
    c, _, edits = fake_cb("rm:on")              # старый переключатель — открывает новое меню
    asyncio.run(main.cb_remind(c))
    assert db.get(5).remind_back == 30 and cb_data(edits[-1][1]) == ["rm:o", "rm:u", "rm:b"]
    c, _, _ = fake_cb("rm:45")                  # старая кнопка минут — перед отключением
    asyncio.run(main.cb_remind(c))
    assert (db.get(5).remind, db.get(5).remind_back) == (45, 30)


def test_migrate_old_toggle(tmp_path):
    """База до разделения: remind_on=0 → перед включением выключено, иначе то же время."""
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE subs(chat_id INTEGER PRIMARY KEY, title TEXT, oblast TEXT, raion TEXT, "
                "power TEXT, queue TEXT, remind INTEGER NOT NULL DEFAULT 30, summary TEXT, quiet TEXT, "
                "lang TEXT, remind_on INTEGER, mute TEXT)")
    con.executemany("INSERT INTO subs(chat_id, remind, remind_on) VALUES(?,?,?)",
                    [(1, 30, None), (2, 45, 1), (3, 60, 0), (4, 0, None)])
    con.commit()
    con.close()
    db = DB(path)
    assert [(db.get(i).remind, db.get(i).remind_back) for i in (1, 2, 3, 4)] == \
        [(30, 30), (45, 45), (60, 0), (0, 0)]
    db.update(1, remind=10)                     # дальше времена независимы
    assert db.get(1).remind_back == 30


def test_remind_command_args():
    assert main.parse_remind_args("30") == {"remind": 30}
    assert main.parse_remind_args("30 15") == {"remind": 30, "remind_up": 15}
    assert main.parse_remind_args("0, 20") == {"remind": 0, "remind_up": 20}
    for bad in (None, "", "x", "200", "1 2 3", "-5"):
        assert main.parse_remind_args(bad) is None
