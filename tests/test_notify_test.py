"""Тестовое уведомление (/test, кнопка под /ping), без сети."""

from datetime import datetime

from bot import main
from bot.config import TZ
from bot.db import DB


def test_text_mentions_quiet_muted_and_missing_oblast(monkeypatch):
    db = DB(":memory:")
    db.ensure(1, "t")
    db.update(1, quiet="23:00-07:00", mute="artillery_shelling")
    sub = db.get(1)
    night = main.test_text(sub, datetime(2026, 12, 13, 23, 30, tzinfo=TZ))
    assert night.startswith("🔔 Тестове сповіщення")
    assert "Зараз тихі години (23:00–07:00)" in night
    assert "Області для тривог не вибрано" in night
    assert "Без сповіщень: Загроза артобстрілу" in night
    day = main.test_text(sub, datetime(2026, 12, 13, 12, 0, tzinfo=TZ))
    assert "Тихі години: 23:00–07:00" in day
    db.update(1, oblast="Одеська область", quiet=None, mute=None, lang="ru")
    plain = main.test_text(db.get(1), datetime(2026, 12, 13, 12, 0, tzinfo=TZ))
    assert plain.startswith("🔔 Тестовое уведомление") and "\n\n" not in plain


def test_rate_limit():
    main._test_at.clear()
    assert main.test_allowed(7, 1000)
    assert not main.test_allowed(7, 1030)
    assert main.test_allowed(8, 1030)        # другой чат — можно
    assert main.test_allowed(7, 1061)


def test_ping_keyboard_has_test_button():
    rows = main.check_kb(None).inline_keyboard
    assert any(b.callback_data == "nt:run" for row in rows for b in row)
