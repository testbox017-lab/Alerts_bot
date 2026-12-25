"""Тревоги одним сообщением, тема группы, «свет в 00:00» без графика на завтра — без сети."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest

from bot import alerts, health, main, power, sender
from bot.config import TZ
from bot.db import DB

CH, KY = "Чернігівська область", "Київська область"


def alert(title, oblast=CH, kind="raion"):
    return {"location_title": title, "location_oblast": oblast, "location_type": kind, "alert_type": "air_raid"}


@pytest.fixture
def db(monkeypatch):
    d = DB(":memory:")
    monkeypatch.setattr(main, "db", d, raising=False)
    monkeypatch.setattr(main, "app_chats", set())
    monkeypatch.setattr(main, "limiter", sender.RateLimiter(10000))
    d.ensure(-1, "g")
    return d


class Bot:
    def __init__(self, bad=None):
        self.sent, self.bad = [], bad

    async def send_message(self, chat_id, text, message_thread_id=None, **kw):
        if self.bad and message_thread_id:
            raise TelegramBadRequest(None, self.bad)
        self.sent.append((text, message_thread_id, kw.get("disable_notification")))


def use(monkeypatch, bot):
    monkeypatch.setattr(main, "bot", bot, raising=False)
    return bot


# ---------- одно сообщение на опрос ----------
def test_alerts_of_one_poll_are_one_message(monkeypatch, db):
    db.update(-1, oblast=f"{CH},{KY}", quiet="00:00-23:59")
    fed = []
    monkeypatch.setattr(main, "feed", lambda c, t: fed.append((t.kind, t.key)))
    bot = use(monkeypatch, Bot())
    new = [alert(KY, KY, "oblast"), alert("Ніжинський район"), alert("Корюківський район")]
    gone = [alert("Прилуцький район"), alert("Бучанський район", KY)]
    cur = {alerts.alert_key(a): a for a in new}
    known = {alerts.alert_key(a): a for a in gone}
    for k in known:
        db.mark_sent(-1, "al|" + k, main.today())
    items = main.alert_items(db.all(), cur, set(cur), known, set(known), {})
    asyncio.run(main._send_alerts(items))
    assert len(fed) == 5 and len({k for _, k in fed}) == 5          # на телефоны — каждая отдельно
    (up, _, up_silent), (down, _, down_silent) = bot.sent
    lines = up.split("\n")
    assert len(lines) == 5
    assert ["Корюків" in lines[0], "Ніжин" in lines[1], KY in lines[2]] == [True] * 3   # порядок чата
    assert lines[3:] == [main.T(None, "level_part"), main.T(None, "level_whole")]
    assert down.count("✅") == 2 and "Прилуцький" in down and "Бучанський" in down
    assert (up_silent, down_silent) == (False, True)


def test_single_alert_message_is_unchanged():
    m = main.tagged("🚨 а\nб", "alert", "k", main.Loud)
    assert main.merge_alerts([(1, m), (2, m)]) == [(1, m), (2, m)]


# ---------- пустой список ----------
def test_empty_list_once_is_not_clear(monkeypatch, db):
    db.update(-1, oblast=CH)
    a = alert("Ніжинський район")
    cur = {alerts.alert_key(a): a}
    polls, sent = [{}, cur, {}, cur, {}, {}], []

    class Stop(Exception):
        pass

    async def fetch():
        return polls.pop(0)

    async def noop(): ...

    def fake_send(items):
        sent.append([t.kind for _, t in items])
        return noop()

    async def sleep(_):
        if not polls:
            raise Stop
    monkeypatch.setattr(main, "fetch_alerts", fetch)
    monkeypatch.setattr(main, "_send_alerts", fake_send)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(Stop):
        asyncio.run(main.alerts_loop())
    assert sent == [["alert"], ["clear"]]       # один пустой ответ между двумя полными — не відбій


# ---------- «свет в 00:00» ----------
def test_no_power_on_reminder_until_tomorrow_is_known():
    now = datetime(2026, 12, 25, 23, 45, tzinfo=TZ)
    day = {"2026-12-25": [["20:00", "24:00"]]}
    assert power.due_reminders(day, now, 30) == []
    assert health.next_reminder(day, now, 30) is None
    assert [k for _, k, _ in power.due_reminders(day | {"2026-12-26": []}, now, 30)] == ["on"]
    # обычное включение днём — как раньше
    noon = datetime(2026, 12, 25, 11, 45, tzinfo=TZ)
    assert [k for _, k, _ in power.due_reminders({"2026-12-25": [["10:00", "12:00"]]}, noon, 30)] == ["on"]


# ---------- тема группы ----------
def topic_cmd(monkeypatch, args=None, thread=7, forum=True):
    out = []

    async def reply(m, text, **kw):
        out.append(text)

    async def admin(*a):
        return True
    monkeypatch.setattr(main, "reply", reply)
    monkeypatch.setattr(main, "is_admin", admin)
    m = SimpleNamespace(chat=SimpleNamespace(id=-1, type="supergroup", is_forum=forum), sender_chat=None,
                        from_user=SimpleNamespace(id=1), message_thread_id=thread, is_topic_message=bool(thread))
    asyncio.run(main.cmd_topic(m, SimpleNamespace(args=args)))
    return out[0]


def test_topic_command(monkeypatch, db):
    assert topic_cmd(monkeypatch) == main.T(None, "topic_set")
    assert db.get(-1).topic == 7 and main.T(None, "d_topic") in main.describe(db.get(-1))
    bot = use(monkeypatch, Bot())
    asyncio.run(main.send(-1, "🚨 x"))
    assert bot.sent[0][:2] == ("🚨 x", 7)
    assert topic_cmd(monkeypatch, "off") == main.T(None, "topic_general") and db.get(-1).topic is None
    assert topic_cmd(monkeypatch, forum=False, thread=None) == main.T(None, "topic_none")


@pytest.mark.parametrize("err,left", [("Bad Request: message thread not found", None),
                                      ("Bad Request: TOPIC_CLOSED", 7)])
def test_lost_topic_falls_back_to_general(monkeypatch, db, err, left):
    db.update(-1, topic=7)
    bot = use(monkeypatch, Bot(err))
    asyncio.run(main.send(-1, "🚨 x"))
    assert bot.sent[0][:2] == ("🚨 x", None) and db.get(-1).topic == left
