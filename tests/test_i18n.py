import re
import sqlite3
from datetime import datetime

from bot import alerts, digest, i18n, main, power
from bot.config import TZ
from bot.db import DB
from bot.regions import OBLASTS

CH = "Чернігівська область"
OBL = {"location_title": CH, "location_type": "oblast", "location_oblast": CH, "alert_type": "air_raid"}
RAION = {"location_title": "Ніжинський район", "location_type": "raion", "location_oblast": CH,
         "location_raion": "Ніжинський район", "alert_type": "air_raid"}


def placeholders(s: str) -> set[str]:
    return set(re.findall(r"{(\w+)}", s))


def test_all_keys_translated_with_same_placeholders():
    assert i18n.UK.keys() == i18n.RU.keys()
    for k in i18n.UK:
        assert placeholders(i18n.UK[k]) == placeholders(i18n.RU[k]), k


def test_every_oblast_has_russian_name():
    assert set(OBLASTS) <= i18n.OBLAST_RU.keys()


def test_unknown_lang_falls_back_to_ukrainian():
    assert i18n.t(None, "no_alerts") == i18n.t("xx", "no_alerts") == "🟢 Тривог немає"
    assert i18n.t("ru", "no_alerts") == "🟢 Тревог нет"


def test_alert_texts_ru():
    assert alerts.fmt_alert(OBL, lang="ru") == "🚨 Воздушная тревога: 🔴 Черниговская область"
    # районы и громады — как в источнике (на украинском), область в скобках — по-русски
    assert alerts.fmt_alert(RAION, True, "ru") == "🚨 Воздушная тревога: 🟡 Ніжинський район (Черниговская обл.)"
    assert alerts.fmt_alert(OBL, lang="ru", legend=True).endswith("\n🔴 Тревога по всей области")
    assert alerts.fmt_clear(OBL, lang="ru") == "✅ Отбой: Черниговская область"
    assert alerts.fmt_clear(OBL) == "✅ Відбій: Чернігівська область"
    many = alerts.fmt_list([OBL], [CH, "Київська область"], "ru")
    assert many.startswith("📍 Черниговская область")
    assert "зеркало" in alerts.source_name("mirror", "ru")
    assert "дзеркало" in alerts.source_name("mirror")


def test_digest_and_power_ru():
    assert digest.fmt_duration(3900, "ru") == "1 ч 5 мин"
    assert [digest.count_word(n, "ru") for n in (1, 3, 5, 11)] == ["тревога", "тревоги", "тревог", "тревог"]
    now = datetime(2026, 11, 27, 7, tzinfo=TZ)
    assert digest.day_text([], [CH], None, now, "ru") == "🕘 За сутки (с 07:00 вчера): тревог не было"
    assert power.fmt_day("2026-11-27", [], "ru") == "27.11: без отключений"
    assert power.fmt_health(None, "X", None, None, "ru") == "✅ График «X» снова обновляется."


def test_lang_column_migration_keeps_old_chats_ukrainian(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)   # база до выбора языка: без столбца lang
    c.execute("CREATE TABLE subs (chat_id INTEGER PRIMARY KEY, title TEXT, oblast TEXT, raion TEXT, "
              "power TEXT, queue TEXT, remind INTEGER NOT NULL DEFAULT 30, summary TEXT, quiet TEXT)")
    c.execute("INSERT INTO subs(chat_id, oblast) VALUES (1, ?)", (CH,))
    c.commit()
    c.close()
    db = DB(path)
    assert db.get(1).lang is None and i18n.norm(db.get(1).lang) == "uk"
    db.update(1, lang="ru")
    assert db.get(1).lang == "ru"


def test_describe_and_menu_per_chat(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=CH, power="chernihiv", queue="1.1", lang="ru")
    text = main.describe(main.db.get(1))
    assert "📍 Область: Черниговская область" in text
    assert "очередь 1.1" in text and "🌐 Язык: русский" in text
    assert main.menu("ru").keyboard[0][0].text == "💡 График света"
    assert main.menu(None).keyboard[0][0].text == "💡 Графік світла"
    assert main.lang_of(1) == "ru" and main.lang_of(999) == "uk"


def test_menu_buttons_match_any_language():
    for key in ("btn_svet", "btn_status", "btn_map", "btn_settings", "btn_help"):
        assert i18n.variants(key) == {i18n.UK[key], i18n.RU[key]}


def test_summary_text_ru(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(5, "t")
    main.db.update(5, oblast=CH, power="chernihiv", queue="1.1", lang="ru")
    main.db.sched_put("chernihiv", "1.1", "2026-11-27", [["06:00", "09:00"]])
    monkeypatch.setattr(main, "last_alerts", {})
    text = main.summary_text(main.db.get(5), datetime(2026, 11, 27, 7, tzinfo=TZ))
    assert "Доброе утро! Сводка на 27.11" in text
    assert "💡 Отключения (очередь 1.1): 06:00–09:00" in text
    assert "🟢 Сейчас тревог нет" in text
