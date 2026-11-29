"""Проверка связи (/ping): статусы, тексты, ближайшая рассылка — без сети."""

import asyncio
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import aiohttp

from bot import alerts, config, health, main
from bot.config import TZ
from bot.db import DB

NOW = datetime(2026, 11, 29, 23, 14, 35, tzinfo=TZ)


def probe(ok=True, ms=120, ago=0, status=200, err=""):
    return health.Probe(ok, ms, NOW - timedelta(seconds=ago), status, err)


def test_probe_line_marks():
    assert health.probe_line("alerts.in.ua", probe(), NOW, "ru") == \
        ("🟢", "alerts.in.ua: HTTP 200, 120 мс")
    assert health.probe_line("x", probe(ago=12), NOW, None) == ("🟢", "x: HTTP 200, 120 мс · 12 с тому")
    assert health.probe_line("x", probe(ms=5000), NOW, None)[0] == "🟡"
    assert health.probe_line("x", probe(False, status=503, err="HTTP 503"), NOW, "ru") == \
        ("🔴", "x: ошибка HTTP 503")
    assert health.probe_line("x", probe(False, status=429, err="HTTP 429"), NOW, None)[0] == "🟡"
    assert health.probe_line("x", None, NOW, None) == ("⚪", "x: ще не перевірялося")
    # текущий источник давно не опрашивался — жёлтый
    mark, line = health.probe_line("x", probe(ago=600), NOW, "ru", stale_after=120)
    assert mark == "🟡" and "нет свежих данных 10 мин" in line


def test_failed_hides_request_details():
    e = aiohttp.ClientResponseError(None, (), status=401, message="no", headers={"Authorization": "KEY"})
    p = health.failed(time.perf_counter(), e)
    assert (p.ok, p.status, p.err) == (False, 401, "HTTP 401")
    assert health.failed(time.perf_counter(), asyncio.TimeoutError()).err == "timeout"


def test_power_line():
    ok_at = NOW - timedelta(minutes=90)
    assert health.power_line("Чернігівобленерго", probe(False, err="timeout"), "unreachable", None,
                             ok_at, NOW, "ru") == ("🔴", "Чернігівобленерго: не загружается 1 ч (timeout)")
    upd = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)
    assert health.power_line("X", probe(), "stale", upd, NOW, NOW, None) == \
        ("🟡", "X: графік не оновлювався з 28.11 10:00")
    assert health.power_line("X", probe(ago=240), None, None, NOW, NOW, None) == \
        ("🟢", "X: HTTP 200, 120 мс · 4 хв тому")
    # одна неудачная загрузка — пока жёлтый
    assert health.power_line("X", probe(False, err="timeout"), None, None, NOW, NOW, None)[0] == "🟡"


def test_title_uptime_version():
    assert health.title(["🟢", "⚪"], "ru") == "📡 Связь в порядке"
    assert health.title(["🟢", "🟡"], "ru") == "📡 Связь есть, но не всё гладко"
    assert health.title(["🟡", "🔴"], None) == "📡 Є проблеми зі зв'язком"
    assert health.fmt_uptime(12 * 3600 + 15 * 60 + 7, "ru") == "12 ч 15 мин"
    assert health.fmt_uptime(3 * 86400 + 4 * 3600, None) == "3 дн 4 год"
    assert health.fmt_version("2929180abcdef", "2026-11-29T21:00:00Z", "ru") == \
        "🏷 Версия бота: 2929180 (29.11.2026)"
    assert health.fmt_version("dev", "", None) == "🏷 Версія бота: dev"


def test_next_reminder_and_summary():
    by_day = {"2026-11-30": [["08:00", "12:00"]]}
    assert health.next_reminder(by_day, NOW, 30) == datetime(2026, 11, 30, 7, 30, tzinfo=TZ)
    later = datetime(2026, 11, 30, 9, 0, tzinfo=TZ)
    assert health.next_reminder(by_day, later, 30) == datetime(2026, 11, 30, 11, 30, tzinfo=TZ)
    assert health.next_reminder(by_day, datetime(2026, 11, 30, 13, 0, tzinfo=TZ), 30) is None
    assert health.next_summary("07:00", NOW) == datetime(2026, 11, 30, 7, 0, tzinfo=TZ)
    assert health.next_summary("23:30", NOW) == datetime(2026, 11, 29, 23, 30, tzinfo=TZ)
    assert health.next_summary(None, NOW) is None


def test_check_text_reuses_current_source(monkeypatch):
    """Текущий источник тревог не опрашиваем заново, остальные — только если данные старые."""
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    monkeypatch.setattr(config, "ALERTS_CHAIN", ["alertsinua", "ukrainealarm", "mirror"])
    monkeypatch.setattr(alerts, "state", alerts._State())
    now = datetime.now(TZ)
    monkeypatch.setattr(alerts, "probes", {
        "alertsinua": health.Probe(True, 150, now - timedelta(seconds=10), 200),
        "ukrainealarm": health.Probe(True, 300, now - timedelta(seconds=100), 200),   # < 5 мин — не трогаем
    })
    pinged = []

    async def fake_ping(session, src):
        pinged.append(src)
        alerts.probes[src] = health.Probe(True, 90, datetime.now(TZ), 200)
        return alerts.probes[src]
    monkeypatch.setattr(alerts, "ping", fake_ping)

    async def get_me(request_timeout=None):
        return None
    monkeypatch.setattr(main, "bot", SimpleNamespace(get_me=get_me), raising=False)
    monkeypatch.setattr(main, "http", None, raising=False)
    main.beats.clear()
    main.db.ensure(1, "t")
    main.db.update(1, power="chernihiv", queue="chernihiv:1.1", summary="07:00")
    monkeypatch.setitem(main.power_probe, "chernihiv", health.Probe(True, 230, now, 200))
    monkeypatch.setitem(main.power_problem, "chernihiv", None)

    text = asyncio.run(main.check_text("ru"))
    assert pinged == ["mirror"]
    lines = text.splitlines()
    assert lines[0] == "📡 Связь в порядке"
    assert any(x.startswith("🟢 Telegram API:") for x in lines)
    assert "🟢 alerts.in.ua: HTTP 200, 150 мс · 10 с назад" in lines
    assert any(x.startswith("🟢 Чернігівобленерго: HTTP 200, 230 мс") for x in lines)
    assert any(x.startswith("🟢 Рассылки: работают, чатов 1, ближайшая ") for x in lines)
    assert lines[-1].startswith("🏷 Версия бота: ")
