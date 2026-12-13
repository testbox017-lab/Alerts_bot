"""Итоги недели: часы без света по графику и тревоги за 7 дней, без сети."""

from datetime import datetime, timedelta

from bot import main, power
from bot.config import TZ
from bot.db import DB, power_fields

MON = datetime(2026, 12, 14, 7, 0, tzinfo=TZ)     # понедельник


def test_outage_minutes():
    assert power.outage_minutes([["08:00", "11:00"], ["10:00", "12:30"]]) == 270
    assert power.outage_minutes([["23:00", "24:00"]]) == 60
    assert power.outage_minutes([]) == 0


def make(monkeypatch, queues):
    db = DB(":memory:")
    monkeypatch.setattr(main, "db", db, raising=False)
    db.ensure(1, "t")
    db.update(1, **power_fields(queues), oblast="Чернігівська область")
    return db


def test_log_power_keeps_yesterday_and_today(monkeypatch):
    db = make(monkeypatch, {"chernihiv": ["1.1"]})
    t = datetime.now(TZ).date()
    days = {(t + timedelta(days=i)).isoformat(): [["08:00", "10:00"]] for i in (-2, -1, 0, 1)}
    monkeypatch.setitem(main.source_cache, "chernihiv", ({"1.1": days}, ""))
    main.log_power("chernihiv")
    logged = {d for (d,) in db.c.execute("SELECT day FROM power_log")}
    assert logged == {(t - timedelta(days=1)).isoformat(), t.isoformat()}   # без позавчера и завтра


def test_week_text_monday_summary(monkeypatch):
    db = make(monkeypatch, {"chernihiv": ["1.1", "2.1"]})
    for i in range(1, 8):
        day = (MON.date() - timedelta(days=i)).isoformat()
        db.power_log_put("chernihiv", "1.1", day, 150)
    db.power_log_put("chernihiv", "1.1", MON.date().isoformat(), 600)    # сегодня — не считается
    db.power_log_put("chernihiv", "2.1", (MON.date() - timedelta(days=1)).isoformat(), 0)
    text = main.summary_text(db.get(1), MON)
    assert "📅 Підсумки тижня" in text
    assert "Без світла за графіком (07.12–13.12)" in text
    assert "Черга 1.1: 17 год 30 хв" in text
    assert "Черга 2.1: без відключень (дані за 1 дн.)" in text
    assert "Чернігівська обл.: тривог не було" in text.split("Тривоги за 7 днів")[1]
    tue = main.summary_text(db.get(1), MON + timedelta(days=1))
    assert "Підсумки тижня" not in tue
    assert "Без світла за графіком" in main.stats_text(db.get(1), 7)
    assert "Без світла за графіком" not in main.stats_text(db.get(1), 1)


def test_week_no_data_and_static_skipped(monkeypatch):
    db = make(monkeypatch, {"chernihiv": ["1.1"], "kherson": ["1.1"]})
    lines = main.week_power_lines(db.get(1), MON)
    assert len(lines) == 2 and "даних ще немає" in lines[1] and "Херсон" not in "".join(lines)
