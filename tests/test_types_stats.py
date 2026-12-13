"""Типы угроз отдельно в /stats и на карте за сутки, без сети."""

from datetime import datetime

from bot import digest, main
from bot.config import TZ

OD = "Одеська область"
NOW = datetime(2026, 12, 13, 18, 0, tzinfo=TZ)


def row(typ, start_h, end_h):
    a = {"location_title": OD, "location_oblast": OD, "location_type": "oblast", "alert_type": typ}
    day = datetime(2026, 12, 13, tzinfo=TZ).timestamp()
    return (a, day + start_h * 3600, day + end_h * 3600)


def test_stats_split_by_type_only_when_several():
    rows = [row("air_raid", 1, 2), row("artillery_shelling", 3, 6), row("air_raid", 10, 11)]
    text = digest.stats_text(rows, [OD], None, NOW, 1, 0)
    assert "Одеська обл.: 3 тривоги, разом 5 год" in text
    assert "   🚨 Повітряна тривога: 2 тривоги, 2 год" in text
    assert "   💥 Загроза артобстрілу: 1 тривога, 3 год" in text
    only_air = digest.stats_text(rows[:1], [OD], None, NOW, 1, 0)
    assert "🚨" not in only_air                       # один тип — без разбивки
    # в утренней сводке разбивки нет
    assert "💥" not in digest.day_text(rows, [OD], None, NOW)


def test_history_type_buttons():
    rows = main.history_kb(["air_raid", "artillery_shelling"], None, None).inline_keyboard
    data = [b.callback_data for r in rows for b in r]
    assert data == ["map:24:air_raid", "map:24:artillery_shelling", "map:gif", "map"]
    rows = main.history_kb(["air_raid", "artillery_shelling"], "artillery_shelling", None).inline_keyboard
    data = [b.callback_data for r in rows for b in r]
    assert data == ["map:24:air_raid", "map:24", "map:gif", "map"]
    assert [b.callback_data for r in main.history_kb(["air_raid"], None, None).inline_keyboard
            for b in r] == ["map:gif", "map"]
