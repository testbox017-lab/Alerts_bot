"""Кнопки вместо команд: карта в нижнем меню, «прибрати ручні правки», отписка с подтверждением."""

import asyncio
from datetime import timedelta

from bot import i18n, main
from bot.db import DB
from tests.test_power_ui import FakeCb

CH = "Чернігівська область"


def setup(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=CH, power="chernihiv", queue="1.1")
    monkeypatch.setattr(main, "is_owner", lambda uid: False)


def texts(markup):
    return [b.text for row in markup.inline_keyboard for b in row] if markup else []


def test_menu_has_map_button():
    for lang in ("uk", "ru"):
        flat = [b.text for row in main.menu(lang).keyboard for b in row]
        assert i18n.t(lang, "btn_map") in flat and len(flat) == 5


def test_clear_button_only_with_current_manual(monkeypatch):
    setup(monkeypatch)
    sub = main.db.get(1)
    clr = i18n.t(None, "manual_clear_btn")
    assert clr not in texts(main.svet_kb(sub))
    old = (main.datetime.now(main.TZ).date() - timedelta(days=2)).isoformat()
    main.db.override_put(1, old, [["06:00", "09:00"]])
    assert clr not in texts(main.svet_kb(sub))       # старые правки кнопку не показывают
    main.db.override_put(1, main.today(), [["06:00", "09:00"]])
    assert clr in texts(main.svet_kb(sub))


def test_clear_button_without_power(monkeypatch):
    setup(monkeypatch)
    main.db.update(1, power=None, queue=None)
    assert main.svet_kb(main.db.get(1)) is None
    main.db.override_put(1, main.today(), [])
    assert texts(main.svet_kb(main.db.get(1))) == [i18n.t(None, "manual_clear_btn")]


def test_clear_callback(monkeypatch):
    setup(monkeypatch)
    main.db.override_put(1, main.today(), [["06:00", "09:00"]])
    c = FakeCb("svet:clr")
    asyncio.run(main.cb_svet_clear(c))
    assert main.db.overrides(1) == {}
    text, markup = c.edits[-1]
    assert text.startswith(i18n.t(None, "manual_cleared"))
    assert i18n.t(None, "manual_clear_btn") not in texts(markup)


def test_settings_has_stop_button():
    assert ("stop:ask" in [b.callback_data for row in main.settings_kb(False, "uk").inline_keyboard for b in row])


def test_stop_asks_then_unsubscribes(monkeypatch):
    setup(monkeypatch)
    c = FakeCb("stop:ask")
    asyncio.run(main.cb_stop(c))
    assert main.db.get(1) is not None                 # только вопрос, ничего не удалено
    assert [d for _, d in c.buttons()] == ["stop:yes", "stop:no"]
    c = FakeCb("stop:no")
    asyncio.run(main.cb_stop(c))
    assert main.db.get(1) is not None
    assert "stop:ask" in [d for _, d in c.buttons()]  # вернулись в настройки
    c = FakeCb("stop:yes")
    asyncio.run(main.cb_stop(c))
    assert main.db.get(1) is None
    assert c.edits[-1][0] == i18n.t(None, "unsubscribed")
