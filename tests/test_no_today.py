"""Источник загрузился, но графика на сегодня в нём нет: предупреждение и пометки, без сети."""
import asyncio
from datetime import datetime, timedelta

import pytest

from bot import main
from bot.config import TZ
from bot.db import DB

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=TZ)
DAY, YESTERDAY = "2026-12-25", "2026-12-24"
IV = [["18:00", "22:00"]]


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def fake_send_many(items):
        out.extend(items)

    db = DB(":memory:")
    db.ensure(1, "me")
    db.update(1, power="chernihiv", queue="chernihiv:1.1,chernihiv:2.1")
    for q in ("1.1", "2.1"):
        db.sched_put("chernihiv", q, YESTERDAY, IV)
    monkeypatch.setattr(main, "db", db, raising=False)
    monkeypatch.setattr(main, "send_many", fake_send_many)
    monkeypatch.setattr(main, "power_problem", {})
    monkeypatch.setattr(main, "today", lambda: DAY)
    return out


def warn(now=NOW, src="chernihiv"):
    asyncio.run(main.warn_no_today(src, now))


def test_warns_once_a_day_with_site(sent):
    warn()
    warn()
    assert len(sent) == 1
    chat, text = sent[0]
    assert chat == 1 and text.startswith("⚠️") and "1.1, 2.1" in text
    assert "chernihivoblenergo.com.ua" in text


def test_waits_after_midnight(sent):
    warn(NOW.replace(hour=0, minute=10))
    assert sent == []
    warn(NOW.replace(hour=0, minute=30))
    assert len(sent) == 1


def test_only_queues_without_schedule(sent):
    main.db.sched_put("chernihiv", "1.1", DAY, [])   # «без отключений» — это тоже график
    warn()
    assert "2.1" in sent[0][1] and "1.1" not in sent[0][1]


def test_silent_when_schedule_or_manual_exists(sent):
    main.db.override_put(1, DAY, IV)
    warn()
    assert sent == []


def test_silent_on_second_day_without_schedule(sent):
    warn(NOW + timedelta(days=1))
    assert sent == []


def test_silent_when_source_has_other_problem(sent):
    main.power_problem["chernihiv"] = "stale"        # о нём уже предупредили отдельно
    warn()
    assert sent == []


def test_note_in_svet_and_summary(sent):
    main.db.update(1, lang="ru")
    sub = main.db.get(1)
    for text in (main.schedule_text(sub), main.summary_text(sub, NOW)):
        assert text.count("Это не значит, что отключений не будет") == 1
        assert "chernihivoblenergo.com.ua" in text
    for q in ("1.1", "2.1"):
        main.db.sched_put("chernihiv", q, DAY, IV)
    for text in (main.schedule_text(sub), main.summary_text(sub, NOW)):
        assert "Это не значит" not in text


def _run_loop_once(monkeypatch, refresh):
    class Stop(Exception):
        pass

    async def stop(_):
        raise Stop

    async def no_health(src):
        return None

    calls = []

    async def fake_warn(src, now):
        calls.append(src)

    monkeypatch.setattr(main, "refresh_source", refresh)
    monkeypatch.setattr(main, "check_power_health", no_health)
    monkeypatch.setattr(main, "warn_no_today", fake_warn)
    monkeypatch.setattr(main.asyncio, "sleep", stop)
    with pytest.raises(Stop):
        asyncio.run(main.power_loop())
    return calls


def test_loop_checks_only_after_successful_load(sent, monkeypatch):
    async def ok(src):
        return {}

    async def fail(src):
        raise OSError("сеть")

    assert _run_loop_once(monkeypatch, fail) == []
    assert _run_loop_once(monkeypatch, ok) == ["chernihiv"]
