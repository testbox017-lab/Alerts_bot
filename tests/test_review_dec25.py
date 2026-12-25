"""Исправления по итогам проверки кода 2026-12-25, без сети."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, User

from bot import alerts, main, power, sender, ukrainealarm
from bot.config import TZ
from bot.db import DB


@pytest.fixture
def db(monkeypatch):
    d = DB(":memory:")
    monkeypatch.setattr(main, "db", d, raising=False)
    monkeypatch.setattr(main, "app_chats", set())
    return d


# ---------- график вернулся после перерыва ----------
def load(monkeypatch, data):
    async def fetch(http, url):
        return data, "25.12.2026 10:00", datetime.now(TZ)
    monkeypatch.setattr(main, "http", None, raising=False)
    monkeypatch.setattr(main.power, "fetch_source", fetch)


def test_schedule_after_gap_is_announced(monkeypatch, db):
    """Источник два дня не давал график, старые дни удалены: новый график — не «первая загрузка»."""
    db.ensure(1, "t")
    db.update(1, power="lviv", queue="lviv:1.1")
    day = main.today()
    load(monkeypatch, {"1.1": {day: [["10:00", "12:00"]]}})
    assert asyncio.run(main.refresh_source("lviv")) == {}           # самая первая загрузка — молча
    db.cleanup("9999-01-01")
    asyncio.run(main.source_queues("lviv"))                         # кнопки не должны съесть новость
    assert not db.sched_has("lviv")
    assert asyncio.run(main.refresh_source("lviv")) == {"1.1": [day]}


def test_new_source_from_buttons_is_stored_at_once(monkeypatch, db):
    day = main.today()
    db.set_setting("sched_seen:lviv", "1")                          # когда-то был выбран, сейчас ни у кого
    load(monkeypatch, {"1.1": {day: [["10:00", "12:00"]]}})
    asyncio.run(main.source_queues("lviv"))
    assert db.sched_get("lviv", "1.1") == {day: [["10:00", "12:00"]]}


def test_maybe_slot_is_possible_outage(monkeypatch):
    slots = {str(h): "yes" for h in range(1, 25)} | {"9": "maybe"}
    assert power.slots_to_intervals(slots) == [["08:00", "09:00"]]
    monkeypatch.setattr(power.config, "POSSIBLE_AS_OFF", False)
    assert power.slots_to_intervals(slots) == []


# ---------- ответ источника тревог без списка тревог — ошибка, а не «відбій» ----------
class Http:
    def __init__(self, *bodies):
        self.bodies = list(bodies)

    def get(self, *a, **kw):
        body = self.bodies.pop(0)

        class R:
            def raise_for_status(self): ...
            async def json(self, **kw): return body
            async def __aenter__(self): return self
            async def __aexit__(self, *a): ...
        return R()


@pytest.mark.parametrize("body", [{}, {"message": "maintenance"}, {"alerts": None}, []])
def test_alertsinua_bad_body_is_error(body):
    with pytest.raises(ValueError):
        asyncio.run(alerts.fetch_alertsinua(Http(body)))


def test_alertsinua_empty_list_is_fine():
    assert asyncio.run(alerts.fetch_alertsinua(Http({"alerts": []}))) == {}


def test_ukrainealarm_bad_bodies(monkeypatch):
    regions = {"1": {"name": "Одеська область", "type": "oblast", "oblast": "Одеська область", "raion": None}}
    monkeypatch.setattr(ukrainealarm, "_regions", regions)
    monkeypatch.setattr(ukrainealarm, "_regions_at", ukrainealarm.time.monotonic())
    with pytest.raises(ValueError):
        asyncio.run(ukrainealarm.fetch_active(Http(None), ""))
    # пустой справочник не затирает хороший
    monkeypatch.setattr(ukrainealarm, "_regions_at", ukrainealarm.time.monotonic() - 10 * 86400)
    assert asyncio.run(ukrainealarm.fetch_active(Http({}, []), "")) == {}
    assert ukrainealarm._regions == regions


# ---------- один зависший чат не задерживает тревоги остальным ----------
def test_stuck_chat_does_not_hold_other_chats(monkeypatch, db):
    async def run():
        free, sent = asyncio.Event(), []

        class Bot:
            async def send_message(self, chat_id, text, **kw):
                if chat_id == 1:
                    await free.wait()
                sent.append((chat_id, text))
        monkeypatch.setattr(main, "bot", Bot(), raising=False)
        monkeypatch.setattr(main, "limiter", sender.RateLimiter(10000))
        a = asyncio.create_task(main._send_alerts([(1, "тривога"), (2, "тривога")]))
        await asyncio.sleep(0.02)
        b = asyncio.create_task(main._send_alerts([(1, "відбій"), (2, "відбій")]))
        await asyncio.sleep(0.05)
        assert sent == [(2, "тривога"), (2, "відбій")]
        free.set()
        await asyncio.gather(a, b)
        assert sent[2:] == [(1, "тривога"), (1, "відбій")]          # порядок в чате сохранён
        assert not main._alert_queue
    asyncio.run(run())


def test_group_limit_pauses_only_that_group(monkeypatch, db):
    """У группы свой лимит (20 сообщений в минуту): её 429 не останавливает рассылку остальным."""
    async def run():
        errors, slept = {-1: 1, 5: 1}, []

        class Bot:
            async def send_message(self, chat_id, text, **kw):
                if errors.pop(chat_id, None):
                    raise TelegramRetryAfter(None, "Too Many Requests", retry_after=30)
        lim = sender.RateLimiter(10000)
        monkeypatch.setattr(main, "bot", Bot(), raising=False)
        monkeypatch.setattr(main, "limiter", lim)

        async def fake_sleep(s):
            slept.append(s)

        async def no_wait(): ...
        monkeypatch.setattr(lim, "wait", no_wait)       # подмена sleep ниже действует и на него
        monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)
        await main._send_part(-1, "x", False, None)
        assert lim.pause_until == 0 and slept == [31]
        await main._send_part(5, "x", False, None)
        assert lim.pause_until > 0                                  # личный чат — общий лимит бота
    asyncio.run(run())


# ---------- приложение ----------
def test_group_migration_keeps_app_feed(db):
    db.ensure(-1, "g")
    main.app_chats.add(-1)
    main.move_chat(-1, -100)
    assert main.app_chats == {-100} and db.get(-100) and not db.get(-1)
    main.move_chat(-1, -100)                                        # повтор ничего не портит
    assert main.app_chats == {-100} and db.get(-100)


def test_fcm_token_belongs_to_one_device(db):
    """Телефон подключили заново под другим именем или к другому чату: push — только один раз."""
    db.app_add(1, "old", "h1", 1)
    db.app_add(2, "new", "h2", 2)
    old, new = db.app_devices(1)[0]["id"], db.app_devices(2)[0]["id"]
    db.app_fcm(old, "token")
    db.app_fcm(new, "token")
    assert db.app_push_targets(1) == [] and db.app_push_targets(2) == [(new, "token")]


def test_gone_token_does_not_drop_fresh_one(monkeypatch, db):
    db.app_add(1, "a", "h1", 1)
    dev = db.app_devices(1)[0]["id"]
    db.app_fcm(dev, "fresh")

    async def gone(*a):
        return "gone"
    monkeypatch.setattr(main, "fcm", SimpleNamespace(send=gone))
    monkeypatch.setattr(main, "http", None, raising=False)
    asyncio.run(main.push_one(dev, "stale", {}))
    assert db.app_push_targets(1) == [(dev, "fresh")]
    asyncio.run(main.push_one(dev, "fresh", {}))
    assert db.app_push_targets(1) == []


@pytest.mark.parametrize("body", [{"oblasts": [{}]}, {"oblasts": [["x"]]}, {"mute": [{}]}])
def test_settings_with_odd_values_is_400_not_500(db, body):
    with pytest.raises(ValueError):
        main.settings_fields(db.ensure(1, "t"), body)


# ---------- кнопки ----------
def callback(monkeypatch, answers):
    msg = InaccessibleMessage(chat=Chat(id=1, type="private"), message_id=5)
    c = CallbackQuery(id="1", from_user=User(id=1, is_bot=False, first_name="x"), chat_instance="1",
                      message=msg, data="set:ob")

    async def answer(self, text=None, show_alert=None, **kw):
        answers.append(text)
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    return c


def test_button_under_too_old_message_answers(monkeypatch, db):
    db.ensure(1, "t")
    answers = []
    c = callback(monkeypatch, answers)
    asyncio.run(main.cb_errors(lambda e, d: main.cb_set(e), c, {}))
    assert answers == [main.T(None, "old_button")]


def test_double_tap_answers_and_other_errors_are_raised(monkeypatch, db):
    answers = []
    c = callback(monkeypatch, answers)

    def failing(text):
        async def h(e, d):
            raise TelegramBadRequest(None, text)
        return h
    asyncio.run(main.cb_errors(failing("Bad Request: message is not modified: …"), c, {}))
    assert answers == [None]
    asyncio.run(main.cb_errors(failing("Bad Request: query is too old and response timeout expired"), c, {}))
    assert answers == [None]
    with pytest.raises(TelegramBadRequest):
        asyncio.run(main.cb_errors(failing("Bad Request: can't parse entities"), c, {}))


def test_fast_taps_do_not_lose_raion(monkeypatch, db):
    """Два нажатия, пока грузится справочник районов: сохраняются оба выбора."""
    ob = "Чернігівська область"
    db.ensure(1, "t")
    db.update(1, oblast=ob)
    oi = main.OBLASTS.index(ob)

    class C:
        from_user = SimpleNamespace(id=1)

        def __init__(self, data):
            async def edit_text(*a, **kw): ...
            self.data = data
            self.message = SimpleNamespace(chat=SimpleNamespace(id=1, type="private", title=None),
                                           edit_text=edit_text)

        async def answer(self, *a, **kw): ...

    async def tree():
        await asyncio.sleep(0.01)
        return {ob: {"А район": [], "Б район": []}}
    monkeypatch.setattr(main, "region_tree", tree)

    async def run():
        await asyncio.gather(main.cb_raion(C(f"rn:t:{oi}:0:0")), main.cb_raion(C(f"rn:t:{oi}:1:0")))
    asyncio.run(run())
    assert db.get(1).raion == f"{ob}/А район,{ob}/Б район"


def test_fast_taps_do_not_lose_power_oblast(monkeypatch, db):
    db.ensure(1, "t")

    class C:
        from_user = SimpleNamespace(id=1)

        def __init__(self, data):
            async def edit_text(*a, **kw): ...
            self.data = data
            self.message = SimpleNamespace(chat=SimpleNamespace(id=1, type="private", title=None),
                                           edit_text=edit_text)

        async def answer(self, *a, **kw): ...

    async def queues(src, refresh=True):
        await asyncio.sleep(0.01)
        return ["1.1"]
    monkeypatch.setattr(main, "source_queues", queues)

    async def run():
        await asyncio.gather(main.cb_power(C("pw:k:lviv")), main.cb_power(C("pw:k:kyiv")))
    asyncio.run(run())
    assert db.get(1).powers == ["lviv", "kyiv"]


def test_svet_accepts_commas(monkeypatch, db):
    db.ensure(1, "t")

    async def reply(*a, **kw): ...
    monkeypatch.setattr(main, "reply", reply)
    m = SimpleNamespace(chat=SimpleNamespace(id=1, type="private"), sender_chat=None,
                        from_user=SimpleNamespace(id=1))
    asyncio.run(main.cmd_svet(m, SimpleNamespace(args="06:00-09:00, 15-18")))
    assert db.overrides(1) == {main.today(): [["06:00", "09:00"], ["15:00", "18:00"]]}


# ---------- запуск и остановка ----------
def test_stop_waits_for_messages_on_the_way(monkeypatch):
    """Деплой во время рассылки: начатые тревоги досылаются, отложенные удаления — не ждём."""
    monkeypatch.setattr(main, "_bg_tasks", set())
    monkeypatch.setattr(main, "_out_tasks", set())

    async def run():
        done = []

        async def out():
            await asyncio.sleep(0.02)
            done.append(1)
        main.bg(out(), out=True)
        slow = main.bg(asyncio.sleep(100))
        t0 = asyncio.get_running_loop().time()
        await main.finish_sending()
        assert done == [1] and asyncio.get_running_loop().time() - t0 < 1
        slow.cancel()
    asyncio.run(run())


def test_start_survives_telegram_error_in_command_menu(monkeypatch):
    class Bot:
        async def set_my_commands(self, *a, **kw):
            raise TelegramNetworkError(None, "timeout")
    monkeypatch.setattr(main, "bot", Bot(), raising=False)
    asyncio.run(main.set_commands())


def test_gap_is_real_two_days():
    """cleanup хранит вчера и сегодня: после двух дней без данных в базе пусто."""
    d = DB(":memory:")
    now = datetime(2026, 12, 25, tzinfo=TZ).date()
    d.sched_put("lviv", "1.1", (now - timedelta(days=2)).isoformat(), [])
    d.cleanup((now - timedelta(days=1)).isoformat())
    assert not d.sched_has("lviv")
