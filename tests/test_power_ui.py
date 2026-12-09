"""Графики света по нескольким областям: кнопки, вывод графика, тексты (без сети)."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

from bot import main
from bot.config import TZ
from bot.db import DB, power_fields

CH, KY = "Чернігівська область", "Київська область"


class FakeCb:
    def __init__(self, data):
        self.data = data
        self.from_user = SimpleNamespace(id=7)
        self.edits, self.answers, self.sent = [], [], []
        chat = SimpleNamespace(id=1, type="private", title=None)

        async def edit_text(text, reply_markup=None):
            self.edits.append((text, reply_markup))

        async def edit_reply_markup(reply_markup=None):
            self.edits.append((None, reply_markup))

        async def answer(text, reply_markup=None, **kw):
            self.sent.append(text)
        self.message = SimpleNamespace(chat=chat, edit_text=edit_text,
                                       edit_reply_markup=edit_reply_markup, answer=answer)

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)

    def buttons(self):
        return [(b.text, b.callback_data) for row in self.edits[-1][1].inline_keyboard for b in row]


def setup(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.source_cache.clear()

    async def fake_refresh(src, store=True):
        main.source_cache[src] = ({"1.1": {}, "1.2": {}, "2.1": {}}, "")
        return {}
    monkeypatch.setattr(main, "refresh_source", fake_refresh)
    main.db.ensure(1, "t")
    main.db.update(1, oblast=f"{CH},{KY}")


def press(handler, data):
    c = FakeCb(data)
    asyncio.run(handler(c))
    return c


def test_pick_two_oblasts_with_own_queues(monkeypatch):
    setup(monkeypatch)
    c = press(main.cb_power, "pw:home")             # нет областей света — сразу выбор области
    assert ("Чернігівська", "pw:k:chernihiv") in c.buttons()
    assert ("Київська", "pw:k:kyiv-region") in c.buttons()
    press(main.cb_power, "pw:k:chernihiv")
    assert main.db.get(1).power_queues == {"chernihiv": []}
    c = press(main.cb_queue, "q:chernihiv:1.1")
    assert ("✅ 1.1", "q:chernihiv:1.1") in c.buttons()
    c = press(main.cb_queue_done, "qd:chernihiv")    # назад к списку областей
    assert ("Чернігівська: 1.1", "pw:o:chernihiv") in c.buttons()
    assert ("➕ Додати область", "pw:add") in c.buttons()
    c = press(main.cb_power, "pw:add")               # предлагаем оставшуюся область тревог
    assert [d for _, d in c.buttons()][:1] == ["pw:k:kyiv-region"]
    press(main.cb_power, "pw:k:kyiv-region")
    c = press(main.cb_power, "pw:done")              # у Київщини ещё нет очереди
    assert c.answers == [main.T(None, "pick_queue_for", x=KY)]
    press(main.cb_queue, "q:kyiv-region:2.1")
    press(main.cb_queue, "q:kyiv-region:1.2")
    sub = main.db.get(1)
    assert sub.power_queues == {"chernihiv": ["1.1"], "kyiv-region": ["1.2", "2.1"]}
    c = press(main.cb_power, "pw:done")
    assert c.edits[-1][0].startswith("Готово!") and c.sent
    assert "Чернігівська область (Чернігівобленерго): черга 1.1" in main.describe(sub)
    assert "Київська область (Київщина (ДТЕК)): черги 1.2, 2.1" in main.describe(sub)
    press(main.cb_power, "pw:rm:chernihiv")          # главной становится Київщина
    assert main.db.get(1).power == "kyiv-region"
    assert all(len(d) <= 64 for _, d in c.buttons())


def test_limits_and_old_buttons(monkeypatch):
    setup(monkeypatch)
    main.db.update(1, power="chernihiv", queue="1.1")    # старый формат
    c = press(main.cb_queue, "q:1.2")                   # старая кнопка — главная область
    assert main.db.get(1).power_queues == {"chernihiv": ["1.1", "1.2"]}
    c = press(main.cb_all_queues, "all:0")
    assert c.edits[-1][0].startswith("📋 Чернігівобленерго")
    many = {k: ["1.1"] for k in ("chernihiv", "kyiv", "kyiv-region", "lviv", "odesa")}
    main.db.update(1, **power_fields(many))
    c = press(main.cb_power, "pw:k:poltava")
    assert c.answers == [main.T(None, "max_power", n=main.MAX_POWER)]
    c = press(main.cb_power, "pw:o:lviv")
    assert "pw:add" not in [d for row in main.power_home(main.db.get(1))[1].inline_keyboard
                            for d in [b.callback_data for b in row]]


def test_schedule_text_grouped_by_oblast(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, **power_fields({"chernihiv": ["1.1"], "kyiv": ["2.1"]}))
    d = main.today()
    main.db.sched_put("chernihiv", "1.1", d, [["06:00", "09:00"]])
    main.db.sched_put("kyiv", "2.1", d, [])
    sub = main.db.get(1)
    text = main.schedule_text(sub)
    assert "📍 Чернігівська область, черга 1.1:" in text
    assert "📍 м. Київ, черга 2.1:" in text and "без відключень" in text
    kb = main.svet_kb(sub)
    assert [b.callback_data for row in kb.inline_keyboard for b in row] == ["all:chernihiv:0", "all:kyiv:0"]
    assert main.queue_tag(sub, "kyiv", "2.1") == " (м. Київ, черга 2.1)"
    monkeypatch.setattr(main, "last_alerts", {})
    now = datetime.fromisoformat(d + "T07:00").replace(tzinfo=TZ)
    summary = main.summary_text(sub, now)
    assert "💡 Відключення (Чернігівська область, черга 1.1): 06:00–09:00" in summary
    assert "💡 Відключення (м. Київ, черга 2.1): без відключень" in summary


def test_single_oblast_output_unchanged(monkeypatch):
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, power="chernihiv", queue="1.1")
    main.db.sched_put("chernihiv", "1.1", main.today(), [["06:00", "09:00"]])
    sub = main.db.get(1)
    assert main.schedule_text(sub).startswith("💡 Відключення:\n")
    assert "💡 Світло: Чернігівобленерго, черга 1.1" in main.describe(sub)
    assert main.queue_tag(sub, "chernihiv", "1.1") == " (черга 1.1)"


def test_kherson_static_reference_no_reminders(monkeypatch):
    import asyncio
    from bot import regions
    assert regions.is_static("kherson") and not regions.is_static("chernihiv")
    monkeypatch.setattr(main, "db", DB(":memory:"), raising=False)
    main.db.ensure(1, "t")
    main.db.update(1, **power_fields({"kherson": ["1.1"]}), remind=30)
    monkeypatch.setattr(main, "http", None, raising=False)
    changed = asyncio.run(main.refresh_source("kherson"))
    assert changed == {}
    sub = main.db.get(1)
    text = main.schedule_text(sub)
    assert "08:00–11:00, 14:00–17:00" in text and "нагадувань за ним немає" in text
    assert "ksoe.com.ua" in main.all_queues_text(sub, "kherson", 0)
    # напоминаний нет даже за 30 минут до отключения
    sent = []

    async def fake_send(items):
        sent.extend(items)
        raise asyncio.CancelledError
    monkeypatch.setattr(main, "send_many", fake_send)
    try:
        asyncio.run(main.reminder_loop())
    except asyncio.CancelledError:
        pass
    assert sent == []
