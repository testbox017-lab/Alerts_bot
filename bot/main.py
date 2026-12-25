"""Telegram-бот: воздушные тревоги + графики отключений света для многих чатов."""

import asyncio
import json
import logging
import re
import time
from collections import deque
from collections.abc import Coroutine
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError, TelegramMigrateToChat,
                                TelegramNetworkError, TelegramRetryAfter, TelegramServerError)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, CallbackQuery, InaccessibleMessage, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup, FSInputFile, BufferedInputFile)

from . import alertmap, alerts, api, applink, backup, config, digest, health, i18n, places, power, push, selfcheck, sender, ukrainealarm
from .config import TZ
from .db import DB, Sub, power_fields
from .regions import OBLASTS, POWER_SOURCES, is_static, sources_for_oblast

log = logging.getLogger("bot")
dp = Dispatcher()
db: DB
bot: Bot
http: aiohttp.ClientSession
# последняя загрузка каждого источника: {src: ({queue: {day: iv}}, update_str)}
source_cache: dict[str, tuple[dict, str]] = {}
# состояние источников графиков: последняя удачная загрузка, lastUpdated, текущая проблема
power_ok_at: dict[str, datetime] = {}
power_updated_at: dict[str, datetime | None] = {}
power_problem: dict[str, str | None] = {}
power_probe: dict[str, health.Probe] = {}   # последний запрос к источнику графика (код, мс)
STARTED = time.monotonic()                  # для аптайма в проверке связи
# последний оборот фоновых циклов (time.monotonic) — по нему видно, что рассылки не зависли
beats: dict[str, float] = {}
# официальные страницы графиков, на которые отправляем при проблемах с источником
POWER_SITES = {"chernihiv": "https://chernihivoblenergo.com.ua/blackouts",
               "chernivtsi": "https://oblenergo.cv.ua/shutdowns/",
               "kherson": "https://ksoe.com.ua/disconnection/"}

T = i18n.t

# ---------- утилиты ----------
def today() -> str:
    return datetime.now(TZ).date().isoformat()


def chat_title(m: Message) -> str:
    c = m.chat
    return c.title or c.full_name or str(c.id)


async def is_admin(chat_id: int, chat_type: str, user_id: int) -> bool:
    if chat_type == "private":
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramBadRequest:
        return False
    return member.status in ("creator", "administrator")


def lang_of(chat_id: int) -> str:
    """Язык чата; для неизвестного чата и старых чатов без выбора — украинский."""
    sub = db.get(chat_id)
    return i18n.norm(sub.lang if sub else None)


async def reply(m: Message, text: str, reply_markup=None, **kw):
    """Ответ в чат. Без своей inline-клавиатуры прикладываем главное меню,
    чтобы нижние кнопки не пропадали (Telegram иногда их теряет: другое устройство,
    очистка истории, старое сообщение с меню удалено)."""
    *head, last = sender.split_text(text)
    for part in head:   # слишком длинный ответ — частями, кнопки под последней
        await m.answer(part, **kw)
    return await m.answer(last, reply_markup=reply_markup or menu(lang_of(m.chat.id)), **kw)


limiter = sender.RateLimiter(config.SEND_RATE)
# фоновые задачи (держим ссылки, чтобы их не собрал GC); _out_tasks — те из них, что шлют
# сообщения: при остановке бота (деплой) их дожидаемся
_bg_tasks: set[asyncio.Task] = set()
_out_tasks: set[asyncio.Task] = set()
STOP_SEND_WAIT = 6   # Docker даёт на остановку 10 с


def bg(coro: Coroutine, out: bool = False) -> asyncio.Task:
    """Запустить в фоне; out — задача отправляет сообщения."""
    t = asyncio.create_task(coro)
    for tasks in (_bg_tasks, _out_tasks) if out else (_bg_tasks,):
        tasks.add(t)
        t.add_done_callback(tasks.discard)
    return t


async def finish_sending():
    """Остановка бота: дослать начатое. Тревога уже отмечена в базе как отправленная, после
    перезапуска бот её не повторит."""
    if _out_tasks:
        _, left = await asyncio.wait(set(_out_tasks), timeout=STOP_SEND_WAIT)
        if left:
            log.warning("остановка: не дождались отправки, задач: %s", len(left))


class Msg(str):
    """Текст с явным видом для приложения (kind: alert/clear/…) и ключом тревоги (key):
    по key відбій заменяет уведомление о тревоге на телефоне. Обычная строка — вид по значку."""
    kind: str | None = None
    key: str | None = None


class Loud(Msg):
    """Текст, который приходит со звуком и в тихие часы (начало тревоги)."""


def tagged(text: str, kind: str, key: str | None = None, cls: type[Msg] = Msg) -> Msg:
    m = cls(text)
    m.kind, m.key = kind, key
    return m


def silent_now(sub: Sub | None, text: str) -> bool:
    if isinstance(text, Loud):
        return False
    return bool(sub and digest.in_quiet(sub.quiet, datetime.now(TZ)))


def feed(chat_id: int, text: str):
    """Копия рассылки в приложение (лента и push). Вызывается до отправки в Telegram: сбой или
    задержка Telegram не должны задерживать тревогу на телефоне."""
    if chat_id in app_chats:
        app_feed(chat_id, text, kind=getattr(text, "kind", None), key=getattr(text, "key", None),
                 silent=silent_now(db.get(chat_id), text))


async def send(chat_id: int, text: str):
    feed(chat_id, text)
    await send_tg(chat_id, text)


async def send_tg(chat_id: int, text: str):
    """Только в Telegram; копию в приложение перед этим отправляет feed()."""
    sub = db.get(chat_id)
    silent = silent_now(sub, text)
    kb_menu = menu(sub.lang if sub else None)
    for part in sender.split_text(text):
        chat_id = await _send_part(chat_id, part, silent, kb_menu, sub.topic if sub else None)
        if chat_id is None:
            return


# чаты, к которым привязано Android-приложение (/app add): им сообщения бота копируются
# в ленту приложения (GET /api/v1/messages). Обновляется при /app add и /app revoke.
app_chats: set[int] = set()


fcm: push.FCM | None = None   # FCM_KEY_FILE задан и ключ прочитан


def app_feed(chat_id: int, text: str, kind: str | None = None, key: str | None = None,
             silent: bool = False, test: bool = False):
    """Сообщение бота — в ленту приложения и push на телефоны этого чата."""
    if chat_id not in app_chats:
        return
    kind = kind or applink.kind_of(text)
    now = time.time()
    try:
        msg_id = db.app_msg_put(chat_id, now, kind, str(text), applink.MSG_KEEP, key, silent)
    except Exception as e:  # noqa: BLE001
        log.warning("лента приложения: %s", e)
        return
    if fcm is not None and db.app_push_targets(chat_id):
        sub = db.get(chat_id)
        data = push.payload(msg_id, kind, str(text), sub.title if sub else None, key, silent,
                            ts=now, test=test)
        bg(push_out(chat_id, data), out=True)


async def push_out(chat_id: int, data: dict[str, str]):
    # телефоны независимо: повторы для одного не задерживают остальные
    await asyncio.gather(*(push_one(dev_id, token, data) for dev_id, token in db.app_push_targets(chat_id)))


async def push_one(dev_id: int, token: str, data: dict[str, str]):
    """Push на один телефон. Временный сбой ("retry") — повторы через push.RETRY_DELAYS секунд;
    порядок «тревога → відбій» при этом хранит само приложение (по номеру сообщения)."""
    for delay in (*push.RETRY_DELAYS, None):
        res = await fcm.send(http, token, data)
        if res == "gone":
            log.info("push: токен телефона %s больше не действует, забываем", dev_id)
            db.app_fcm_gone(dev_id, token)
        if res != "retry":
            return
        if delay is None:
            log.warning("push: сообщение %s на телефон %s не ушло, попытки кончились", data.get("id"), dev_id)
            return
        await asyncio.sleep(delay)


async def push_probe(dev: dict, probe: str, delay: int) -> str:
    """«Проверить push» в приложении: пробный push только на этот телефон, без ленты и Telegram.
    Сразу — одна попытка и её итог; с паузой — отправка в фоне."""
    sub = db.get(dev["chat_id"])
    data = push.payload(0, "alert", T(sub.lang if sub else None, "app_test_push"), sub.title if sub else None,
                        ts=time.time() + delay, test=True)
    del data["id"]      # не из ленты: номера сообщения у проверки нет
    data["probe"] = probe
    if delay:
        async def later():
            await asyncio.sleep(delay)
            await push_one(dev["id"], dev["fcm"], data)
        bg(later())
        return "ok"
    res = await fcm.send(http, dev["fcm"], data)
    if res == "gone":
        db.app_fcm_gone(dev["id"], dev["fcm"])
    return res


def move_chat(old_id: int, new_id: int):
    """Группа стала супергруппой: настройки и лента приложения — на новый id."""
    db.move_chat(old_id, new_id)
    if old_id in app_chats:
        app_chats.discard(old_id)
        app_chats.add(new_id)


async def _send_part(chat_id: int, text: str, silent: bool, kb_menu, topic: int | None = None) -> int | None:
    """Одно сообщение с повторами. -> chat_id (мог смениться) или None, если чат
    недоступен и остальные части слать не надо. topic — тема группы (/topic)."""
    for attempt in range(config.SEND_ATTEMPTS):
        await limiter.wait()
        try:
            await bot.send_message(chat_id, text, disable_web_page_preview=True,
                                   disable_notification=silent, reply_markup=kb_menu,
                                   message_thread_id=topic)
            log.info("sent to %s: %s", chat_id, text[:80])
            limiter.success()
            return chat_id
        except TelegramRetryAfter as e:
            if chat_id < 0:
                # у группы свой лимит (~20 сообщений в минуту): ждёт только она, иначе одна
                # группа с потоком тревог задерживала бы их всем
                log.warning("Telegram 429: группа %s ждёт %s с", chat_id, e.retry_after)
                await asyncio.sleep(e.retry_after + 1)
            else:
                limiter.pause(e.retry_after + 1)
        except TelegramMigrateToChat as e:
            # группа стала супергруппой: у неё новый id, переносим настройки и шлём туда
            log.info("chat %s migrated to %s", chat_id, e.migrate_to_chat_id)
            move_chat(chat_id, e.migrate_to_chat_id)
            chat_id = e.migrate_to_chat_id
        except TelegramBadRequest as e:
            err = str(e).lower()
            if topic is None or not ("thread not found" in err or "topic" in err):
                log.warning("send to %s failed: %s", chat_id, e)
                return None
            # тему удалили или закрыли — тревогу не теряем, шлём в «General»
            log.warning("chat %s: тема %s недоступна (%s), шлём в General", chat_id, topic, e)
            if "not found" in err or "deleted" in err:
                db.update(chat_id, topic=None)
            topic = None
        except (TelegramNetworkError, TelegramServerError) as e:
            # сбой сети или 5xx у Telegram — не теряем тревогу, пробуем ещё раз
            log.warning("send to %s failed (%s), retry", chat_id, e)
            await asyncio.sleep(2 * (attempt + 1))
        except TelegramForbiddenError:
            log.info("chat %s blocked/kicked the bot, removing", chat_id)
            db.delete(chat_id)
            return None
        except Exception as e:  # noqa: BLE001
            log.warning("send to %s failed: %s", chat_id, e)
            return None
    log.warning("send to %s dropped after %s attempts: %s",
                chat_id, config.SEND_ATTEMPTS, text[:80])
    return chat_id


async def send_many(items: list[tuple[int, str]]):
    for chat_id, text in items:      # сначала всем телефонам, потом очередь Telegram
        feed(chat_id, text)
    await sender.broadcast(items, send_tg, config.SEND_CONCURRENCY)


# Тревоги, которые ещё не ушли в Telegram, по чатам. Порядок важен только внутри чата: чат, где
# отправка застряла (сеть, лимит группы), не задерживает следующие тревоги остальным.
_alert_queue: dict[int, deque[str]] = {}
_alert_busy: set[int] = set()


async def _drain_alerts(chat_id: int, _text: str):
    """Отправить всё, что накопилось чату. Уже отправляет другая пачка — она заберёт и наше."""
    if chat_id in _alert_busy:
        return
    _alert_busy.add(chat_id)
    try:
        while q := _alert_queue.get(chat_id):
            await send_tg(chat_id, q.popleft())
        _alert_queue.pop(chat_id, None)
    finally:
        _alert_busy.discard(chat_id)


def merge_alerts(items: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Тревоги одного опроса для чата — одним сообщением, відбої — другим (в тихие часы они без
    звука, а тревоги со звуком). Расшифровка меток 🔴/🟡 — один раз, в конце."""
    groups: dict[tuple[int, bool], list[str]] = {}
    for chat_id, text in items:
        groups.setdefault((chat_id, isinstance(text, Loud)), []).append(text)
    out = []
    for (chat_id, loud), texts in groups.items():
        if len(texts) == 1:
            out.append((chat_id, texts[0]))
        elif loud:
            heads, notes = zip(*(t.partition("\n")[::2] for t in texts))
            legend = [n for n in dict.fromkeys(notes) if n]
            out.append((chat_id, tagged("\n".join([*heads, *legend]), "alert", cls=Loud)))
        else:
            out.append((chat_id, tagged("\n".join(texts), "clear")))
    return out


async def _send_alerts(items: list[tuple[int, str]]):
    for chat_id, text in items:      # телефонам — каждую отдельно: відбій заменяет свою тревогу
        feed(chat_id, text)
    items = merge_alerts(items)
    for chat_id, text in items:
        _alert_queue.setdefault(chat_id, deque()).append(text)
    await sender.broadcast(items, _drain_alerts, config.SEND_CONCURRENCY)


def _menu(lang: str) -> ReplyKeyboardMarkup:
    b = [[T(lang, "btn_svet"), T(lang, "btn_status")],
         [T(lang, "btn_map"), T(lang, "btn_settings"), T(lang, "btn_help")]]
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=x) for x in row] for row in b],
                               resize_keyboard=True, is_persistent=True)


MENUS = {lang: _menu(lang) for lang in i18n.TEXTS}


def menu(lang: str | None) -> ReplyKeyboardMarkup:
    return MENUS[i18n.norm(lang)]


# нижние кнопки ловим на любом языке: после смены языка у кого-то может
# остаться старая клавиатура
BTN_SVET = F.text.in_(i18n.variants("btn_svet"))
BTN_STATUS = F.text.in_(i18n.variants("btn_status"))
BTN_SETTINGS = F.text.in_(i18n.variants("btn_settings"))
BTN_HELP = F.text.in_(i18n.variants("btn_help"))
BTN_MAP = F.text.in_(i18n.variants("btn_map"))
REMIND_CHOICES = [[0, 5, 10, 15, 30], [45, 60, 90, 120]]
SUMMARY_CHOICES = ["06:00", "07:00", "08:00", "09:00"]
QUIET_CHOICES = ["22:00-07:00", "23:00-07:00", "23:00-08:00", "00:00-07:00"]


def settings_kb(owner: bool = False, lang: str | None = None) -> InlineKeyboardMarkup:
    rows = [[(T(lang, "set_oblast"), "set:ob"), (T(lang, "set_power"), "set:pw")],
            [(T(lang, "set_remind"), "set:rm"), (T(lang, "set_summary"), "set:sm")],
            [(T(lang, "set_quiet"), "set:qt"), (T(lang, "lang_btn"), "set:lg")],
            [(T(lang, "set_types"), "set:ty"), (T(lang, "set_check"), "hc:run")]]
    if owner:   # источник общий для всех чатов — кнопка только владельцу бота
        rows[-1].append((T(lang, "set_source"), "src:menu"))
    rows.append([(T(lang, "stop_btn"), "stop:ask")])
    return kb(rows)


def lang_kb(where: str) -> InlineKeyboardMarkup:
    """where: "s" — из настроек, "o" — при первом /start (дальше выбор областей)."""
    return kb([[(name, f"lg:{code}:{where}") for code, name in i18n.LANGS.items()]])


# ---------- первый источник тревог (общий для всех чатов, меняет только владелец) ----------
def owner_ids() -> list[int]:
    if config.ADMIN_IDS:
        return sorted(config.ADMIN_IDS)
    o = db.setting("owner")
    return [int(o)] if o else []


def is_owner(user_id: int) -> bool:
    if config.ADMIN_IDS:
        return user_id in config.ADMIN_IDS
    return db.setting("owner") == str(user_id)


def source_text(lang: str | None = None) -> str:
    chain = " → ".join(alerts.source_name(s, lang) for s in config.ALERTS_CHAIN)
    text = "\n".join([T(lang, "src_first", x=alerts.source_name(config.ALERTS_CHAIN[0], lang)),
                      T(lang, "src_chain", x=chain),
                      T(lang, "src_now", x=alerts.source_name(None, lang), n=alerts.poll_seconds())])
    if "ukrainealarm" in config.SOURCES:
        text += "\n\n" + T(lang, "src_ua_note")
    return text + "\n\n" + T(lang, "src_ask")


def source_kb(lang: str | None = None) -> InlineKeyboardMarkup:
    first = config.ALERTS_CHAIN[0]
    names = {"alertsinua": "alerts.in.ua", "ukrainealarm": "ukrainealarm.com",
             "mirror": T(lang, "mirror") + " siren.pp.ua"}
    return kb([[(("✅ " if s == first else "") + names.get(s, s), f"src:{s}")]
               for s in config.SOURCES])


def kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def chunk(items: list, n: int) -> list[list]:
    return [items[i:i + n] for i in range(0, len(items), n)]


MAX_OBLASTS = 5


def oblast_prompt(lang: str | None) -> str:
    return T(lang, "oblast_prompt", n=MAX_OBLASTS)


def oblast_kb(selected: list[str], lang: str | None = None, where: str = "") -> InlineKeyboardMarkup:
    """where="s" — открыт из «Області й райони»: «Готово» возвращает туда, а не к свету."""
    btns = [(("✅ " if o in selected else "") + i18n.oblast_btn(o, lang), f"ob:{i}")
            for i, o in enumerate(OBLASTS)]
    rows = chunk(btns, 2)
    rows.append([(T(lang, "done_btn"), "obd" + (":s" if where else ""))])
    return kb(rows)


MAX_POWER = 5    # областей (поставщиков) с графиком света на чат
MAX_QUEUES = 5   # очередей в каждой области


def power_name(src: str) -> str:
    return POWER_SOURCES[src][0] if src in POWER_SOURCES else src


def power_oblast(src: str, lang: str | None) -> str:
    """Область поставщика для людей («Київська область», «м. Київ»)."""
    return i18n.oblast(POWER_SOURCES[src][2], lang) if src in POWER_SOURCES else src


def power_oblast_btn(src: str, lang: str | None) -> str:
    return i18n.oblast_btn(POWER_SOURCES[src][2], lang) if src in POWER_SOURCES else src


def queue_kb(src: str, queues: list[str], selected: list[str], lang: str | None = None) -> InlineKeyboardMarkup:
    per_row = 6 if len(queues) > 20 else 4
    rows = chunk([(("✅ " if q in selected else "") + q, f"q:{src}:{q}") for q in queues], per_row)
    rows.append([(T(lang, "done_btn"), f"qd:{src}")])
    rows.append([(T(lang, "pw_remove_btn"), f"pw:rm:{src}")])
    return kb(rows)


def queue_label(lang: str | None, qs: list[str]) -> str:
    if not qs:
        return T(lang, "no_queue")
    return T(lang, "queue_one" if len(qs) == 1 else "queue_many", x=", ".join(qs))


def power_home(sub: Sub) -> tuple[str, InlineKeyboardMarkup]:
    """Экран «Світло і черги»: выбранные области (нажать — сменить очереди), добавить, готово."""
    lang = sub.lang
    pq = sub.power_queues
    rows = [[(power_oblast_btn(src, lang) + ": " + (", ".join(qs) or "—"), f"pw:o:{src}")]
            for src, qs in pq.items()]
    if len(pq) < MAX_POWER:
        rows.append([(T(lang, "pw_add_btn"), "pw:add")])
    rows.append([(T(lang, "no_power"), "pw:-")])
    rows.append([(T(lang, "done_btn"), "pw:done")])
    lines = [T(lang, "pw_item", oblast=power_oblast(src, lang), name=power_name(src),
               queues=queue_label(lang, qs)) for src, qs in pq.items()]
    return T(lang, "pw_home", n=MAX_POWER) + "\n\n" + "\n".join(lines), kb(rows)


def power_add(sub: Sub, show_all: bool = False) -> tuple[str, InlineKeyboardMarkup]:
    """Выбор области для графика: сначала области тревог чата, «Інша область…» — все."""
    lang = sub.lang
    chosen = sub.powers
    suggested = [k for o in sub.oblasts for k in sources_for_oblast(o) if k not in chosen]
    if not suggested:
        show_all = True
    keys = [k for o in OBLASTS for k in sources_for_oblast(o)] if show_all else suggested
    rows = chunk([(("✅ " if k in chosen else "") + power_oblast_btn(k, lang), f"pw:k:{k}") for k in keys], 2)
    if not show_all:
        rows.append([(T(lang, "other_provider"), "pw:all")])
    rows.append([(T(lang, "rn_back_btn"), "pw:home")] if chosen else [(T(lang, "no_power"), "pw:-")])
    return T(lang, "whose_power"), kb(rows)


def power_entry(sub: Sub) -> tuple[str, InlineKeyboardMarkup]:
    return power_home(sub) if sub.powers else power_add(sub)


def describe(sub: Sub) -> str:
    lang, obs = sub.lang, sub.oblasts
    names = ", ".join(i18n.oblast(o, lang) for o in obs) or T(lang, "d_none")
    lines = [T(lang, "d_oblast" if len(obs) <= 1 else "d_oblasts", x=names)]
    if sub.raion:
        lines.append(T(lang, "d_raion", x=places.describe(sub.raion, obs, lang)))
    pq = sub.power_queues
    if len(pq) == 1:
        src, qs = next(iter(pq.items()))
        lines.append(T(lang, "d_power", name=power_name(src), queues=queue_label(lang, qs)))
    elif pq:
        lines.append(T(lang, "d_power_many") + "\n" + "\n".join(
            T(lang, "pw_item", oblast=power_oblast(src, lang), name=power_name(src),
              queues=queue_label(lang, qs)) for src, qs in pq.items()))
    else:
        lines.append(T(lang, "d_power_off"))
    lines.append(remind_line(sub))
    lines.append(T(lang, "d_summary", x=sub.summary) if sub.summary else T(lang, "d_summary_off"))
    lines.append(T(lang, "d_quiet", x=quiet_label(sub.quiet)) if sub.quiet else T(lang, "d_quiet_off"))
    muted = [typ for typ in alerts.ALERT_TYPES if typ in sub.muted]
    if muted:
        lines.append(T(lang, "d_muted", x=", ".join(type_name(typ, lang) for typ in muted)))
    if sub.topic:
        lines.append(T(lang, "d_topic"))
    lines.append(T(lang, "d_lang"))
    return "\n".join(lines)


def type_name(typ: str, lang: str | None) -> str:
    """«Загроза артобстрілу» без значка — для списков."""
    return T(lang, typ).split(" ", 1)[-1]


def types_kb(sub: Sub) -> InlineKeyboardMarkup:
    """Типы тревог: ✅ — уведомлять, 🔕 — не уведомлять; нажатие переключает."""
    lang, muted = sub.lang, sub.muted
    rows = [[(("🔕 " if typ in muted else "✅ ") + type_name(typ, lang), f"ty:{typ}")]
            for typ in alerts.ALERT_TYPES]
    rows.append([(T(lang, "done_btn"), "ty:done")])
    return kb(rows)


def quiet_label(spec: str) -> str:
    return spec.replace("-", "–")


# ---------- статистика и утренняя сводка ----------
def stats_text(sub: Sub, days: int) -> str:
    now = datetime.now(TZ)
    rows = db.alert_rows((now - timedelta(days=days + 1)).timestamp())
    text = digest.stats_text(rows, sub.oblasts, sub.raion, now, days, db.alert_log_since(), sub.lang)
    if days > 1:
        pw = week_power_lines(sub, now)
        if pw:
            text += "\n\n" + "\n".join(pw)
    return text


def stats_kb(days: int, lang: str | None = None) -> InlineKeyboardMarkup:
    return kb([[(("✅ " if d == days else "") + T(lang, label), f"st:{d}")
                for d, label in ((1, "today_tab"), (7, "days7_tab"))]])


def summary_text(sub: Sub, now: datetime) -> str:
    day, lang = now.date().isoformat(), sub.lang
    parts = [T(lang, "morning", d=f"{now:%d.%m}")]
    if sub.powers or db.overrides(sub.chat_id):
        per_queue = db.schedules_for(sub, day)
        if not per_queue:
            parts.append(T(lang, "no_sched_today"))
        for (src, q), by_day in per_queue.items():
            tag = queue_tag(sub, src, q)
            if day not in by_day:
                parts.append(T(lang, "sched_q_none", tag=tag))
            else:
                body = ", ".join(f"{a}–{b}" for a, b in by_day[day]) or T(lang, "no_outages")
                parts.append(T(lang, "sched_q", tag=tag, body=body))
        if per_queue and any(is_static(s) for s, _ in per_queue):
            parts[-1] += static_note([s for s, _ in per_queue], lang)
        parts[-1] += no_today_note(sub, day)
    if sub.oblasts:
        rows = db.alert_rows((now - timedelta(days=1)).timestamp())
        parts.append(digest.day_text(rows, sub.oblasts, sub.raion, now, lang))
        if last_alerts is not None:
            mine = [a for a in last_alerts.values()
                    if alerts.matches(a, sub.oblast, sub.raion)]
            parts.append(T(lang, "now_alerts", x=alerts.fmt_list(mine, sub.oblasts, lang))
                         if mine else T(lang, "now_no_alerts"))
    if now.weekday() == 0:   # понедельник — итоги прошлой недели
        week = week_text(sub, now)
        if week:
            parts.append(week)
    return "\n\n".join(parts)


async def summary_loop():
    while True:
        beats["summary"] = time.monotonic()
        now = datetime.now(TZ)
        day = now.date().isoformat()
        items = []
        for sub in db.all():
            key = f"summary|{day}"
            if not digest.summary_due(sub.summary, now) or db.was_sent(sub.chat_id, key):
                continue
            if not sub.oblasts and not sub.powers:
                continue
            try:
                text = summary_text(sub, now)
            except Exception as e:  # noqa: BLE001
                log.warning("summary for %s failed: %s", sub.chat_id, e)
                continue
            db.mark_sent(sub.chat_id, key, day, commit=False)
            items.append((sub.chat_id, text))
        db.commit()
        db.alert_log_cleanup((now - timedelta(days=config.ALERT_LOG_DAYS)).timestamp())
        await send_many(items)
        await asyncio.sleep(30)


def queue_tag(sub: Sub, src: str, q: str) -> str:
    """Подпись очереди в сводке и напоминаниях: « (черга 1.1)» или, если областей
    с графиком несколько, « (Київська область, черга 1.1)»."""
    if not q:
        return ""
    if len(sub.powers) > 1:
        return T(sub.lang, "tag_ob_queue", oblast=power_oblast(src, sub.lang), q=q)
    return T(sub.lang, "tag_queue", q=q)


def static_note(srcs, lang: str | None) -> str:
    """Пометка под графиком, если среди областей есть довідковий (Херсон)."""
    return "".join("\n\n" + T(lang, "static_note", name=power_name(s), site=POWER_SITES.get(s, ""))
                   for s in dict.fromkeys(srcs) if is_static(s))


def missing_today(sub: Sub, day: str) -> list[tuple[str, str]]:
    """Очереди чата, для которых нет графика на день (ни от источника, ни вручную)."""
    return [(src, q) for (src, q), by_day in db.schedules_for(sub, day).items()
            if q and not is_static(src) and day not in by_day]


def site_line(src: str, lang: str | None) -> str:
    site = POWER_SITES.get(src)
    return T(lang, "health_site", site=site) if site else T(lang, "health_site_any")


def no_today_note(sub: Sub, day: str) -> str:
    """Пометка под графиком: графика на сегодня нет, но отключения возможны."""
    srcs = list(dict.fromkeys(src for src, _ in missing_today(sub, day)))
    if not srcs:
        return ""
    lines = dict.fromkeys(site_line(src, sub.lang) for src in srcs)
    return "\n\n" + "\n".join([T(sub.lang, "no_today_note"), *lines])


def has_manual(chat_id: int) -> bool:
    """Есть ли ручные правки /svet на сегодня или позже (старые дни не показываются)."""
    t = today()
    return any(d >= t for d in db.overrides(chat_id))


def svet_kb(sub: Sub) -> InlineKeyboardMarkup | None:
    srcs = sub.powers
    rows: list[list[tuple[str, str]]] = []
    if len(srcs) == 1:
        rows = [[(T(sub.lang, "all_queues_btn"), f"all:{srcs[0]}:0")]]
    elif srcs:
        rows = chunk([(T(sub.lang, "all_queues_ob_btn", x=power_oblast_btn(src, sub.lang)), f"all:{src}:0")
                      for src in srcs], 2)
    if has_manual(sub.chat_id):
        rows.append([(T(sub.lang, "manual_clear_btn"), "svet:clr")])
    return kb(rows) if rows else None


def all_queues_text(sub: Sub, src: str, offset: int) -> str:
    lang = sub.lang
    day = (datetime.now(TZ).date() + timedelta(days=offset)).isoformat()
    data = db.sched_day(src, day)
    title = f"📋 {power_name(src)}, {T(lang, 'today' if offset == 0 else 'tomorrow')} "
    if not data:
        return title + f"({power.fmt_day(day, [])[:5]}): " + T(lang, "no_sched_yet")
    mine = sub.queues_of(src)
    lines = []
    for q in sorted(data, key=power.queue_sort_key):
        body = ", ".join(f"{a}–{b}" for a, b in data[q]) or T(lang, "no_outages")
        mark = "👉 " if q in mine else ""
        lines.append(f"{mark}{q}: {body}")
    return title + f"({power.fmt_day(day, [])[:5]})\n" + "\n".join(lines) + static_note([src], lang)


def schedule_text(sub: Sub) -> str:
    lang = sub.lang
    per_queue = db.schedules_for(sub, today())
    if not any(per_queue.values()):
        return T(lang, "sched_unknown") + no_today_note(sub, today())
    manual = db.overrides(sub.chat_id)
    main_src = sub.main_power or ""

    def lines(src: str, data: dict) -> list[str]:
        mine = src in ("", main_src)   # ручные правки — только у главной области
        return [power.fmt_day(d, iv, lang) + (" ✍️" if mine and d in manual else "") for d, iv in data.items()]

    if len(per_queue) == 1:
        (src, _), data = next(iter(per_queue.items()))
        return T(lang, "outages") + ":\n" + "\n".join(lines(src, data)) + static_note([src], lang) \
            + no_today_note(sub, today())
    many_ob = len(sub.powers) > 1

    def title(src: str, q: str) -> str:
        if not q:
            return T(lang, "manual_title")
        if many_ob:
            return T(lang, "ob_queue_title", oblast=power_oblast(src, lang), q=q)
        return T(lang, "queue_title", q=q)

    parts = [title(src, q) + ":\n" + ("\n".join(lines(src, data)) or T(lang, "no_sched_yet"))
             for (src, q), data in per_queue.items()]
    return T(lang, "outages") + "\n\n" + "\n\n".join(parts) + static_note([s for s, _ in per_queue], lang) \
        + no_today_note(sub, today())


# ---------- источники графиков ----------
async def refresh_source(src: str, store: bool = True) -> dict[str, list[str]]:
    """Загружает источник, сохраняет в БД. Возвращает {queue: [изменённые дни]}.
    store=False — только обновить список очередей (source_cache), базу не трогать."""
    t0 = time.perf_counter()
    try:
        data, upd, updated_at = await power.fetch_source(http, POWER_SOURCES[src][1])
    except Exception as e:
        power_probe[src] = health.failed(t0, e)
        raise
    power_probe[src] = health.passed(t0)
    source_cache[src] = (data, upd)
    power_ok_at[src] = datetime.now(TZ)
    power_updated_at[src] = updated_at
    if not store:
        return {}
    if is_static(src):
        # довідковий графік щодня «оновлюється» на новий день — не розсилаємо це
        for q, days in data.items():
            for day, iv in days.items():
                db.sched_put(src, q, day, iv)
        db.commit()
        return {}
    # первая загрузка источника — без «графік оновлено». Отметка — в settings, а не по пустой
    # таблице sched: после двух дней без данных она тоже пуста, и вернувшийся график приходил молча
    first = not sched_known(src)
    t = today()
    changed: dict[str, list[str]] = {}
    for q, days in data.items():
        old = db.sched_get(src, q)
        for day, iv in days.items():
            if day >= t and old.get(day) != iv:
                db.sched_put(src, q, day, iv)
                if not first:
                    changed.setdefault(q, []).append(day)
    if first and db.sched_has(src):
        db.set_setting(f"sched_seen:{src}", "1")
    db.commit()
    return changed


def sched_known(src: str) -> bool:
    """График этого источника уже хоть раз загружали."""
    return db.sched_has(src) or db.setting(f"sched_seen:{src}") is not None


async def check_power_health(src: str):
    """Один раз предупреждаем подписчиков источника о проблеме и один раз — когда прошла."""
    problem = power.health_problem(datetime.now(TZ), power_ok_at[src], power_updated_at.get(src))
    # состояние храним в БД: иначе после каждого деплоя бот снова рассылал бы
    # то же предупреждение «график устарел»
    was = power_problem.get(src, db.setting(f"power_problem:{src}") or None)
    if problem == was or (problem is None and src not in power_updated_at):
        # без единой удачной загрузки после запуска «всё снова хорошо» не объявляем
        power_problem[src] = was
        return
    power_problem[src] = problem
    db.set_setting(f"power_problem:{src}", problem or "")
    log.warning("power source %s health: %s -> %s", src, was, problem)
    args = (problem, POWER_SOURCES[src][0], power_updated_at.get(src), POWER_SITES.get(src))
    await send_many([(sub.chat_id, power.fmt_health(*args, sub.lang))
                     for sub in db.all() if src in sub.powers])


NO_TODAY_GRACE = timedelta(minutes=30)   # после полуночи ждём: источники переходят на новый день не сразу


async def warn_no_today(src: str, now: datetime):
    """Источник загрузился, но графика на сегодня у очереди нет, хотя вчера был, — сразу
    предупреждаем, один раз за день. Время обновления файла тут не помогает: сборщик
    переписывает его и без новых данных. Если графика не было и вчера, молчим, чтобы не
    повторять это каждый день, когда отключений не планируют. Появится график — придёт
    обычное «графік оновлено»."""
    day = now.date().isoformat()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if is_static(src) or power_problem.get(src) or now - midnight < NO_TODAY_GRACE:
        return
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    key = f"nosched|{src}|{day}"
    items = []
    for sub in db.all():
        if db.was_sent(sub.chat_id, key):
            continue
        lost = [(s, q) for s, q in missing_today(sub, day)
                if s == src and yesterday in db.sched_get(s, q)]
        if not lost:
            continue
        db.mark_sent(sub.chat_id, key, day, commit=False)
        items.append((sub.chat_id, T(sub.lang, "no_today_warn", name=power_name(src),
                                     tag=queues_tag(sub, lost)) + "\n" + site_line(src, sub.lang)))
    db.commit()
    if items:
        log.warning("power source %s: no schedule for %s", src, day)
        await send_many(items)


async def power_loop():
    while True:
        beats["power"] = time.monotonic()
        db.cleanup((datetime.now(TZ).date() - timedelta(days=1)).isoformat())
        db.power_log_cleanup((datetime.now(TZ).date() - timedelta(days=POWER_LOG_DAYS)).isoformat())
        # источник могли убрать из regions.py, а в БД он остался — пропускаем
        for src in db.used_sources() & POWER_SOURCES.keys():
            power_ok_at.setdefault(src, datetime.now(TZ))  # отсчёт «не грузится» — с запуска
            try:
                changed = await refresh_source(src)
                log_power(src)
            except Exception as e:  # noqa: BLE001
                log.warning("power source %s: %s", src, e)
                changed = {}
                loaded = False
            else:
                loaded = True
            await check_power_health(src)
            if loaded:
                await warn_no_today(src, datetime.now(TZ))
            if not changed:
                continue
            upd = source_cache[src][1]
            items = []
            for sub in db.all():
                mine = [q for q in sub.queues_of(src) if q in changed]
                if not mine:
                    continue
                # ручные правки /svet действуют только на главную область чата
                manual = db.overrides(sub.chat_id) if src == sub.main_power else {}
                many_ob = len(sub.powers) > 1
                for q in mine:
                    sched = db.sched_get(src, q)
                    lines = [power.fmt_day(d, sched[d], sub.lang) for d in sorted(changed[q])]
                    note = "\n" + T(sub.lang, "manual_note") if \
                        any(d in manual for d in changed[q]) else ""
                    head = T(sub.lang, "sched_updated_ob", oblast=power_oblast(src, sub.lang), q=q, upd=upd) \
                        if many_ob else T(sub.lang, "sched_updated", q=q, upd=upd)
                    items.append((sub.chat_id, head + "\n" + "\n".join(lines) + note))
            await send_many(items)
        await asyncio.sleep(config.POWER_POLL_SECONDS)


POWER_LOG_DAYS = 60   # сколько дней хранить часы без света по графику


def log_power(src: str):
    """Запомнить, сколько часов без света по графику вчера и сегодня у каждой очереди
    источника: сам график (sched) хранится только до вчера, а итогам недели нужны 7 дней.
    Сегодняшнее значение переписывается, пока график меняется; вчерашнее — уже окончательное."""
    if is_static(src) or src not in source_cache:
        return
    t = datetime.now(TZ).date()
    days = {(t - timedelta(days=1)).isoformat(), t.isoformat()}
    for q, by_day in source_cache[src][0].items():
        for day, iv in by_day.items():
            if day in days:
                db.power_log_put(src, q, day, power.outage_minutes(iv))
    db.commit()


def week_power_lines(sub: Sub, now: datetime) -> list[str]:
    """Часы без света по графику за 7 полных дней до сегодня у очередей чата."""
    lang = sub.lang
    last = now.date() - timedelta(days=1)
    first = last - timedelta(days=6)
    pairs = [(src, q) for src in sub.powers if not is_static(src) for q in sub.queues_of(src)]
    if not pairs:
        return []
    lines = [T(lang, "week_power", a=f"{first:%d.%m}", b=f"{last:%d.%m}")]
    for src, q in pairs:
        minutes, ndays = db.power_log_sum(src, q, first.isoformat(), last.isoformat())
        name = queue_tag(sub, src, q).strip(" ()")
        if len(sub.powers) <= 1:   # «Черга 1.1»; «м. Київ, черга 3.2» не трогаем
            name = name[:1].upper() + name[1:]
        if not ndays:
            lines.append(T(lang, "week_power_nodata", name=name))
            continue
        line = T(lang, "week_power_line", name=name, dur=digest.fmt_duration(minutes * 60, lang)
                 if minutes else T(lang, "week_power_zero"))
        if ndays < 7:
            line += T(lang, "week_power_days", n=ndays)
        lines.append(line)
    return lines


def week_text(sub: Sub, now: datetime) -> str:
    """Итоги недели (в утренней сводке по понедельникам): тревоги за 7 дней и часы без света."""
    lang = sub.lang
    parts = [T(lang, "week_title")]
    if sub.oblasts:
        since = (now - timedelta(days=7)).timestamp()
        rows = db.alert_rows(since)
        parts.append("\n".join([T(lang, "week_alerts")] + digest.stats_lines(
            rows, sub.oblasts, sub.raion, since, now.timestamp(), lang)))
    pw = week_power_lines(sub, now)
    if pw:
        parts.append("\n".join(pw))
    return "\n\n".join(parts) if len(parts) > 1 else ""


def queues_tag(sub: Sub, pairs: list[tuple[str, str]]) -> str:
    """Подпись к напоминанию сразу для нескольких очередей с одинаковым временем:
    « (черги 1.1, 3.2)» или « (Київська область, черга 3.2; Чернігівська область, черги 1.1, 2.1)»."""
    pairs = [(src, q) for src, q in pairs if q]
    if len(pairs) <= 1:
        return queue_tag(sub, *pairs[0]) if pairs else ""
    by_src: dict[str, list[str]] = {}
    for src, q in pairs:
        by_src.setdefault(src, []).append(q)
    if len(sub.powers) <= 1:
        return T(sub.lang, "tag_queues", q=", ".join(q for _, q in pairs))
    parts = [T(sub.lang, "ob_queues" if len(qs) > 1 else "ob_queue",
               oblast=power_oblast(src, sub.lang), q=", ".join(qs)) for src, qs in by_src.items()]
    return f" ({'; '.join(parts)})"


def due_for(sub: Sub, now: datetime) -> list[tuple[str, datetime, list[str], str]]:
    """Напоминания чата, которые пора слать: [(kind, момент, ключи для sent, подпись очередей)].
    Очереди с одинаковым моментом и видом события собраны в одно сообщение."""
    since = (now.date() - timedelta(days=1)).isoformat()
    # довідковий графік (Херсон) діє не щодня — по нему не напоминаем и не считаем его
    # очередью: иначе с ним одна настоящая очередь получала подпись и другой ключ sent
    per_queue = {k: v for k, v in db.schedules_for(sub, since).items() if not is_static(k[0])}
    many = len(per_queue) > 1
    groups: dict[tuple[str, datetime], tuple[list[str], list[tuple[str, str]]]] = {}
    for (src, q), by_day in per_queue.items():
        # ключ для очередей главной области — как до нескольких областей,
        # чтобы после обновления не пришло повторное напоминание
        qkey = q if src in ("", sub.main_power) else f"{src}:{q}"
        for key, kind, t in power.due_reminders(by_day, now, sub.remind, sub.remind_back):
            key = f"{qkey}|{key}" if many else key
            if db.was_sent(sub.chat_id, key):
                continue
            keys, pairs = groups.setdefault((kind, t), ([], []))
            keys.append(key)
            pairs.append((src, q))
    return [(kind, t, keys, queues_tag(sub, pairs) if many else "")
            for (kind, t), (keys, pairs) in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0]))]


async def reminder_loop():
    while True:
        beats["reminder"] = time.monotonic()
        now = datetime.now(TZ)
        items = []
        for sub in db.all():
            if not sub.remind and not sub.remind_back:
                continue
            for kind, t, keys, tag in due_for(sub, now):
                left = max(0, round((t - now).total_seconds() / 60))
                text = T(sub.lang, "remind_off_msg" if kind == "off" else "remind_on_msg",
                         left=left, hhmm=f"{t:%H:%M}", tag=tag)
                for key in keys:
                    db.mark_sent(sub.chat_id, key, t.date().isoformat(), commit=False)
                items.append((sub.chat_id, text))
        db.commit()
        await send_many(items)
        await asyncio.sleep(30)


# ---------- тревоги ----------
# последний снимок тревог из alerts_loop: /status берёт его, а не делает
# лишний запрос (у ключа ukrainealarm лимит ~1 запрос в минуту)
last_alerts: dict[str, dict] | None = None
last_alerts_at = 0.0


async def fetch_alerts() -> dict[str, dict]:
    return await alerts.fetch_active(http)


async def current_alerts() -> dict[str, dict]:
    if last_alerts is not None and time.monotonic() - last_alerts_at < 3 * alerts.poll_seconds():
        return last_alerts
    return await fetch_alerts()


# если бот лежал не дольше этого (деплой, перезапуск), после запуска сверяемся
# со снимком тревог до перезапуска: тревоги, начавшиеся и закончившиеся за время
# простоя, всё равно приходят. После долгого простоя старые «відбої» не шлём.
RESUME_SECONDS = 600


def marks_since() -> float:
    """С какого момента бот отмечает, о каких тревогах сообщил чату. Тревоги, начавшиеся
    раньше (до обновления), закрываются по-старому — иначе их відбій не пришёл бы никому."""
    v = db.setting("alert_marks_since")
    if not v:
        v = str(time.time())
        db.set_setting("alert_marks_since", v)
    return float(v)


def alert_items(subs, current: dict, new_keys, known: dict, gone_keys,
                closed: dict[str, tuple[float, float, int]]) -> list[tuple[int, str]]:
    """Сообщения о новых тревогах и відбоях для всех чатов. О начале тревоги чату ставится
    отметка al|<ключ>, и відбій приходит только при ней: если тип тревоги включили, область
    или район добавили, пока тревога шла, «відбій» без «тривоги» не придёт."""
    since = marks_since()
    day = today()
    items = []
    for sub in subs:
        many = len(sub.oblasts) > 1
        muted = sub.muted
        for a in alerts.in_order((current[k] for k in new_keys), sub.oblasts):
            k = alerts.alert_key(a)
            if alerts.matches(a, sub.oblast, sub.raion) and not alerts.is_muted(a, muted):
                items.append((sub.chat_id, tagged(alerts.fmt_alert(a, many, sub.lang, legend=True),
                                                  "alert", k, Loud)))
                db.mark_sent(sub.chat_id, "al|" + k, day, commit=False)
        for a in alerts.in_order((known[k] for k in gone_keys), sub.oblasts):
            k = alerts.alert_key(a)
            if not alerts.matches(a, sub.oblast, sub.raion) or alerts.is_muted(a, muted):
                continue
            start = closed[k][0] if k in closed else None
            if (start is None or start >= since) and not db.was_sent(sub.chat_id, "al|" + k):
                continue   # о начале этой тревоги чат не знал
            text = alerts.fmt_clear(a, many, sub.lang)
            if k in closed:   # длительность и номер за сутки из alert_log
                s, end, nth = closed[k]
                text += "\n" + digest.clear_took(end - s, nth, sub.lang)
            items.append((sub.chat_id, tagged(text, "clear", k)))
    db.alert_marks_drop(gone_keys)
    db.commit()
    return items


async def alerts_loop():
    global last_alerts, last_alerts_at
    known: dict[str, dict] | None = None
    seen = db.setting("alerts_seen")   # последний опрос до перезапуска — для журнала тревог
    try:
        if seen and time.time() - float(seen) <= RESUME_SECONDS:
            known = db.open_alerts()
    except Exception as e:  # noqa: BLE001
        log.warning("alert log resume: %s", e)
    first = True
    empty = False     # прошлый опрос вернул пустой список, хотя тревоги шли
    marks_since()   # запомнить момент обновления до первой тревоги
    while True:
        beats["alerts"] = time.monotonic()
        try:
            current = await fetch_alerts()
            if not current and known and not empty:
                # все тревоги Украины разом не заканчиваются: скорее сбой источника. Ждём второго
                # пустого ответа, чтобы не разослать ложные «відбої»
                empty = True
                raise ValueError("источник вернул пустой список, проверяю следующим опросом")
            empty = False
            last_alerts, last_alerts_at = current, time.monotonic()
            closed: dict[str, tuple[float, float, int]] = {}
            try:
                closed = db.alerts_sync(current, time.time(),
                                        gone_at=float(seen) if first and seen else None)
                first = False
            except Exception as e:  # noqa: BLE001
                log.warning("alert log: %s", e)
            if known is None:
                db.alert_marks_prune(current)   # после долгого простоя — старые отметки не нужны
            else:
                new_keys = current.keys() - known.keys()
                gone_keys = known.keys() - current.keys()
                if new_keys or gone_keys:
                    log.info("alerts: +%s -%s", [current[k]["location_title"] for k in new_keys],
                             [known[k]["location_title"] for k in gone_keys])
                    items = alert_items(db.all(), current, new_keys, known, gone_keys, closed)
                    # рассылка идёт в фоне, опрос тревог не ждёт её окончания;
                    # в каждом чате порядок сохраняется, так что «відбій» не обгонит тревогу
                    bg(_send_alerts(items), out=True)
            known = current
        except Exception as e:  # noqa: BLE001
            log.warning("alerts error: %s", alerts.err_text(e))
        await asyncio.sleep(alerts.poll_seconds())


# ---------- команды ----------
async def guard(m: Message) -> bool:
    # анонимный админ группы пишет от имени самой группы (from_user — служебный
    # GroupAnonymousBot, не админ), раньше такие админы не могли ничего настроить
    if m.sender_chat is not None and m.sender_chat.id == m.chat.id:
        return True
    if m.from_user and await is_admin(m.chat.id, m.chat.type, m.from_user.id):
        return True
    await reply(m, T(lang_of(m.chat.id), "admins_only"))
    return False


@dp.message(CommandStart())
async def cmd_start(m: Message):
    if not await guard(m):
        return
    new = db.get(m.chat.id) is None
    sub = db.ensure(m.chat.id, chat_title(m))
    if new:   # новый чат: сначала язык, потом области (cb_lang)
        return await reply(m, T(None, "lang_pick"), reply_markup=lang_kb("o"))
    await reply(m, T(sub.lang, "hello"))
    await reply(m, oblast_prompt(sub.lang), reply_markup=oblast_kb(sub.oblasts, sub.lang))


@dp.message(Command("lang"))
@dp.message(Command("language"))
async def cmd_lang(m: Message):
    if not await guard(m):
        return
    db.ensure(m.chat.id, chat_title(m))
    await reply(m, T(None, "lang_pick"), reply_markup=lang_kb("s"))


@dp.callback_query(F.data.startswith("lg:"))
async def cb_lang(c: CallbackQuery):
    if not await cb_guard(c):
        return
    _, code, where = (c.data.split(":") + ["s"])[:3]
    chat = c.message.chat
    db.ensure(chat.id, chat.title or chat.full_name)
    db.update(chat.id, lang=i18n.norm(code))
    sub = db.get(chat.id)
    lang = sub.lang
    await c.message.edit_text(T(lang, "lang_set"))
    # нижнюю клавиатуру нельзя отредактировать — присылаем новую на выбранном языке
    await reply(c.message, T(lang, "hello" if where == "o" else "menu_below"))
    if where == "o":
        await reply(c.message, oblast_prompt(lang), reply_markup=oblast_kb(sub.oblasts, lang))
    else:
        await reply(c.message, describe(sub) + "\n\n" + T(lang, "what_change"),
                    reply_markup=settings_kb(is_owner(c.from_user.id), lang))
    await c.answer()


@dp.message(Command("help"))
@dp.message(Command("menu"))
@dp.message(BTN_HELP)
async def cmd_help(m: Message):
    lang = lang_of(m.chat.id)
    await reply(m, T(lang, "help") + "\n\n" + T(lang, "help_source", source=alerts.source_name(None, lang)))


@dp.message(Command("settings"))
@dp.message(BTN_SETTINGS)
async def cmd_settings(m: Message):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "not_set_up"))
    await reply(m, describe(sub) + "\n\n" + T(sub.lang, "what_change"),
                reply_markup=settings_kb(is_owner(m.from_user.id), sub.lang))


@dp.message(Command("stop"))
async def cmd_stop(m: Message):
    if not await guard(m):
        return
    lang = lang_of(m.chat.id)
    db.delete(m.chat.id)
    await m.answer(T(lang, "unsubscribed"), reply_markup=menu(lang))


@dp.message(Command("status"))
@dp.message(BTN_STATUS)
async def cmd_status(m: Message):
    sub = db.get(m.chat.id)
    lang = sub.lang if sub else None
    if not sub or not sub.oblast:
        return await reply(m, T(lang, "need_oblast"))
    try:
        cur = await current_alerts()
    except Exception as e:  # noqa: BLE001
        return await reply(m, T(lang, "alerts_api_error", x=alerts.err_text(e)))
    mine = [a for a in cur.values() if alerts.matches(a, sub.oblast, sub.raion)]
    text = alerts.fmt_list(mine, sub.oblasts, lang) if mine else T(lang, "no_alerts")
    await reply(m, text + "\n\n" + T(lang, "source_line", source=alerts.source_name(None, lang)),
                reply_markup=kb([[(T(lang, "map_btn"), "map"), (T(lang, "stats_btn"), "st:1")]]))


def topic_of(m) -> int | None:
    """Тема форума, из которой пришла команда или кнопка: ответ — туда же, а не в «General»."""
    return getattr(m, "message_thread_id", None) if getattr(m, "is_topic_message", None) else None


async def map_image(cur: dict, sub: Sub | None) -> tuple[bytes, list, datetime]:
    """Картинка карты тревог по снимку cur -> (png, состояния областей, момент)."""
    lang = sub.lang if sub else None
    # поиск громад (похожие названия) и рисование — не в цикле событий, чтобы не тормозить опросы
    pic = await asyncio.to_thread(alertmap.analyze, list(cur.values()))
    mine = sub.oblasts if sub else []
    now = datetime.now(TZ)
    png = await asyncio.to_thread(alertmap.render, pic.states, mine, lang, pic.areas, pic.loose,
                                  pic.approx, now.strftime("%d.%m.%Y %H:%M"))
    return png, pic.states, now


async def map_png(sub: Sub | None) -> bytes:
    """Карта тревог сейчас — для приложения (GET /api/v1/map.png)."""
    return (await map_image(await current_alerts(), sub))[0]


async def send_map(chat_id: int, sub: Sub | None, topic: int | None = None):
    """Карта тревог по всей Украине из последнего снимка (без лишних запросов к API)."""
    lang = sub.lang if sub else None
    try:
        cur = await current_alerts()
    except Exception as e:  # noqa: BLE001
        return await bot.send_message(chat_id, T(lang, "alerts_api_error", x=alerts.err_text(e)),
                                      message_thread_id=topic)
    mine = sub.oblasts if sub else []
    try:
        png, states, now = await map_image(cur, sub)
    except Exception as e:  # noqa: BLE001
        log.exception("карта тревог")
        return await bot.send_message(chat_id, T(lang, "map_error", x=alerts.err_text(e)),
                                      message_thread_id=topic)
    text = alertmap.caption(states, mine, lang, now.strftime("%H:%M"))
    text += "\n" + T(lang, "source_line", source=alerts.source_name(None, lang))
    await bot.send_photo(chat_id, BufferedInputFile(png, "alerts_map.png"), caption=text[:1024],
                         message_thread_id=topic, reply_markup=kb([[(T(lang, "hist_btn"), "map:24")]]))


def history_kb(types: list[str], typ: str | None, lang: str | None) -> InlineKeyboardMarkup:
    """Под картой за сутки: только один тип угрозы (если за сутки их было больше одного)."""
    rows = []
    if len(types) > 1 or typ:
        btns = [(T(lang, "hist_type_btn", x=T(lang, t)), f"map:24:{t}") for t in types if t != typ]
        if typ:
            btns.append((T(lang, "hist_all_btn"), "map:24"))
        rows += chunk(btns, 1)
    rows.append([(T(lang, "gif_btn"), "map:gif"), (T(lang, "map_now_btn"), "map")])
    return kb(rows)


def types_since(rows, since: float) -> list[str]:
    """Типы тревог, которые шли после since (строки журнала alert_log)."""
    return [t for t in alerts.ALERT_TYPES
            if any(a.get("alert_type") == t and (e is None or e > since) for a, _, e in rows)]


def map24_types() -> list[str]:
    since = time.time() - 86400
    return types_since(db.alert_rows(since), since)


async def map24_png(sub: Sub | None, typ: str | None = None) -> bytes:
    """Карта тревог за сутки — для приложения (GET /api/v1/map24.png)."""
    lang = sub.lang if sub else None
    now = datetime.now(TZ)
    start = now - timedelta(days=1)
    since, until = start.timestamp(), now.timestamp()
    period = f"{start:%d.%m %H:%M} – {now:%d.%m %H:%M}"
    rows = db.alert_rows(since)
    if typ in alerts.ALERT_TYPES:
        rows = [r for r in rows if r[0].get("alert_type") == typ]
        period = f"{type_name(typ, lang)} · {period}"
    hist = await asyncio.to_thread(alertmap.history, rows, since, until)
    return await asyncio.to_thread(alertmap.render_history, hist, sub.oblasts if sub else [], lang, period)


async def send_history_map(chat_id: int, sub: Sub | None, topic: int | None = None,
                           typ: str | None = None):
    """Карта за последние сутки из журнала alert_log: цвет — сколько часов была тревога.
    typ — только этот тип угрозы (кнопки под картой)."""
    lang = sub.lang if sub else None
    now = datetime.now(TZ)
    start = now - timedelta(days=1)
    since, until = start.timestamp(), now.timestamp()
    period = f"{start:%d.%m %H:%M} – {now:%d.%m %H:%M}"
    rows = db.alert_rows(since)
    types = types_since(rows, since)
    img_period = period
    if typ in alerts.ALERT_TYPES:
        rows = [r for r in rows if r[0].get("alert_type") == typ]
        img_period = f"{type_name(typ, lang)} · {period}"   # на картинке шрифт без эмодзи
        period = f"{T(lang, typ)} · {period}"
    else:
        typ = None
    mine = sub.oblasts if sub else []
    log_since = db.alert_log_since()
    log_from = ""
    if log_since is None or log_since > since:
        log_from = f"{datetime.fromtimestamp(log_since or until, TZ):%d.%m %H:%M}"
    try:
        hist = await asyncio.to_thread(alertmap.history, rows, since, until)
        png = await asyncio.to_thread(alertmap.render_history, hist, mine, lang, img_period)
    except Exception as e:  # noqa: BLE001
        log.exception("карта тревог за сутки")
        return await bot.send_message(chat_id, T(lang, "map_error", x=alerts.err_text(e)),
                                      message_thread_id=topic)
    text = alertmap.history_caption(rows, since, until, mine, sub.raion if sub else None,
                                    lang, period, log_from)
    await bot.send_photo(chat_id, BufferedInputFile(png, "alerts_24h.png"), caption=text[:1024],
                         message_thread_id=topic, reply_markup=history_kb(types, typ, lang))


_gif_cache: dict[tuple, tuple[float, bytes]] = {}   # (язык, области) → (когда нарисована, GIF)
GIF_CACHE_SECONDS = 120


async def history_gif(sub: Sub | None, now: datetime | None = None) -> bytes:
    """GIF: карта тревог по часам за сутки (для чата и приложения)."""
    lang = sub.lang if sub else None
    until = (now or datetime.now(TZ)).timestamp()
    since = until - 86400
    mine = tuple(sub.oblasts) if sub else ()
    # Кэш — по возрасту, а не по «корзине» времени: иначе два запроса подряд на границе
    # двухминутки рисовали GIF заново (и тест кэша изредка падал).
    key = (i18n.norm(lang), mine)
    made, gif = _gif_cache.get(key, (0.0, None))
    if gif is None or until - made >= GIF_CACHE_SECONDS:
        rows = db.alert_rows(since)
        gif = await asyncio.to_thread(alertmap.animate, rows, since, until, mine, lang,
                                      lambda t: f"{datetime.fromtimestamp(t, TZ):%d.%m %H:%M}")
        _gif_cache.clear()          # храним только последнюю: старые не нужны
        _gif_cache[key] = (until, gif)
    return gif


async def send_history_gif(chat_id: int, sub: Sub | None, topic: int | None = None):
    """Анимация за сутки: карта тревог по часам (GIF)."""
    lang = sub.lang if sub else None
    now = datetime.now(TZ)
    start = now - timedelta(days=1)
    try:
        gif = await history_gif(sub, now)
    except Exception as e:  # noqa: BLE001
        log.exception("анимация карты тревог")
        return await bot.send_message(chat_id, T(lang, "map_error", x=alerts.err_text(e)),
                                      message_thread_id=topic)
    period = f"{start:%d.%m %H:%M} – {now:%d.%m %H:%M}"
    await bot.send_animation(chat_id, BufferedInputFile(gif, "alerts_24h.gif"),
                             caption=T(lang, "gif_caption", x=period), message_thread_id=topic,
                             reply_markup=kb([[(T(lang, "hist_btn"), "map:24"), (T(lang, "map_now_btn"), "map")]]))


MAP24_ARGS = {"24", "24h", "24г", "доба", "добу", "сутки", "day"}


@dp.message(Command("map"))
async def cmd_map(m: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg in MAP24_ARGS:     # /map 24, /map доба — карта за сутки
        return await send_history_map(m.chat.id, db.get(m.chat.id), topic_of(m))
    if arg in ("gif", "гиф", "анімація", "анимация"):
        return await send_history_gif(m.chat.id, db.get(m.chat.id), topic_of(m))
    await send_map(m.chat.id, db.get(m.chat.id), topic_of(m))


@dp.message(Command("map24"))
async def cmd_map24(m: Message):
    await send_history_map(m.chat.id, db.get(m.chat.id), topic_of(m))


@dp.message(BTN_MAP)
async def btn_map(m: Message):
    await send_map(m.chat.id, db.get(m.chat.id), topic_of(m))


@dp.callback_query(F.data == "map:gif")
async def cb_map_gif(c: CallbackQuery):
    await c.answer(T(lang_of(c.message.chat.id), "gif_wait"))
    await send_history_gif(c.message.chat.id, db.get(c.message.chat.id), topic_of(c.message))


@dp.message(Command("mapgif"))
async def cmd_map_gif(m: Message):
    await send_history_gif(m.chat.id, db.get(m.chat.id), topic_of(m))


@dp.callback_query(F.data.startswith("map:24"))
async def cb_map24(c: CallbackQuery):
    await c.answer()
    typ = c.data[7:] or None          # map:24:artillery_shelling — только этот тип
    await send_history_map(c.message.chat.id, db.get(c.message.chat.id), topic_of(c.message), typ)


@dp.callback_query(F.data == "map")
async def cb_map(c: CallbackQuery):
    await c.answer()
    await send_map(c.message.chat.id, db.get(c.message.chat.id), topic_of(c.message))


@dp.message(Command("stats"))
async def cmd_stats(m: Message):
    sub = db.get(m.chat.id)
    if not sub or not sub.oblast:
        return await reply(m, T(sub.lang if sub else None, "need_oblast"))
    await reply(m, stats_text(sub, 1), reply_markup=stats_kb(1, sub.lang))


@dp.callback_query(F.data.startswith("st:"))
async def cb_stats(c: CallbackQuery):
    sub = db.get(c.message.chat.id)
    if not sub or not sub.oblast:
        return await c.answer(T(sub.lang if sub else None, "need_oblast"), show_alert=True)
    days = 7 if c.data == "st:7" else 1
    text = stats_text(sub, days)
    try:
        if c.message.text and c.message.text.startswith("📊"):
            await c.message.edit_text(text, reply_markup=stats_kb(days, sub.lang))
        else:   # кнопка под «Тривоги зараз» — статистику отдельным сообщением
            await c.message.answer(text, reply_markup=stats_kb(days, sub.lang))
    except TelegramBadRequest:   # текст не изменился
        pass
    await c.answer()


OFF_WORDS = ("off", "0", "-", "вимкнути", "выключить")


@dp.message(Command("summary"))
async def cmd_summary(m: Message, command: CommandObject):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    lang = sub.lang
    arg = (command.args or "").strip().lower()
    if not arg:
        return await reply(m, summary_prompt(sub), reply_markup=summary_kb(lang))
    if not await guard(m):
        return
    if arg in OFF_WORDS:
        value = None
    else:
        try:
            value = digest.parse_hhmm(arg)
        except ValueError:
            return await reply(m, T(lang, "summary_bad"))
    db.update(m.chat.id, summary=value)
    await reply(m, T(lang, "summary_at", x=value) if value else T(lang, "summary_off"))


@dp.message(Command("quiet"))
async def cmd_quiet(m: Message, command: CommandObject):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    lang = sub.lang
    arg = (command.args or "").strip().lower()
    if not arg:
        return await reply(m, quiet_prompt(sub), reply_markup=quiet_kb(lang))
    if not await guard(m):
        return
    if arg in OFF_WORDS:
        value = None
    else:
        try:
            value = digest.parse_quiet(arg)
        except ValueError:
            return await reply(m, T(lang, "quiet_bad"))
    db.update(m.chat.id, quiet=value)
    await reply(m, T(lang, "quiet_set", x=quiet_label(value)) if value else T(lang, "quiet_off"))


def summary_prompt(sub: Sub) -> str:
    now = T(sub.lang, "summary_now", x=sub.summary) if sub.summary else T(sub.lang, "off")
    return T(sub.lang, "summary_prompt", now=now)


def summary_kb(lang: str | None = None) -> InlineKeyboardMarkup:
    return kb([[(t, f"sm:{t}") for t in SUMMARY_CHOICES], [(T(lang, "off_btn"), "sm:-")]])


def quiet_prompt(sub: Sub) -> str:
    now = quiet_label(sub.quiet) if sub.quiet else T(sub.lang, "off")
    return T(sub.lang, "quiet_prompt", now=now)


def quiet_kb(lang: str | None = None) -> InlineKeyboardMarkup:
    return kb(chunk([(quiet_label(q), f"qt:{q}") for q in QUIET_CHOICES], 2)
              + [[(T(lang, "off_btn"), "qt:-")]])


@dp.message(Command("source"))
async def cmd_source(m: Message):
    uid = m.from_user.id
    lang = lang_of(m.chat.id)
    if not config.ADMIN_IDS and db.setting("owner") is None and m.chat.type == "private":
        db.set_setting("owner", str(uid))   # первый, кто спросил в личке, — владелец
        log.info("bot owner set to %s", uid)
    if not is_owner(uid):
        return await reply(m, T(lang, "src_owner_only"))
    await reply(m, source_text(lang), reply_markup=source_kb(lang))


@dp.callback_query(F.data.startswith("src:"))
async def cb_source(c: CallbackQuery):
    lang = lang_of(c.message.chat.id)
    if not is_owner(c.from_user.id):
        return await c.answer(T(lang, "owner_only"), show_alert=True)
    src = c.data[4:]
    if src in config.SOURCES and src != config.ALERTS_CHAIN[0]:
        alerts.set_first(src)
        db.set_setting("alerts_first", src)
        log.info("alerts source chain set by %s: %s", c.from_user.id, config.ALERTS_CHAIN)
    try:
        await c.message.edit_text(source_text(lang), reply_markup=source_kb(lang))
    except TelegramBadRequest:   # нажали на уже выбранный — текст не изменился
        pass
    await c.answer()


# ---------- резервная копия базы ----------
def backup_dir():
    return config.DB_PATH.parent / "backups"


async def send_backup(chat_id: int, path, caption: str):
    await bot.send_document(chat_id, FSInputFile(path), caption=caption, disable_notification=True)


async def do_backup(to: list[int]):
    path = backup.make_backup(db.c, backup_dir(), datetime.now(TZ), config.BACKUP_KEEP)
    log.info("backup saved: %s", path)
    for uid in to:
        lang = lang_of(uid)
        caption = T(lang, "backup_caption", name=path.name, summary=backup.summary(db.c, lang))
        try:
            await send_backup(uid, path, caption)
        except Exception as e:   # владелец не писал боту в личку и т.п. — копия на диске всё равно есть
            log.warning("backup not sent to %s: %s", uid, e)
    return path


async def backup_loop():
    if config.BACKUP_HOUR < 0:
        return
    while True:
        now = datetime.now(TZ)
        await asyncio.sleep((backup.next_run(now, config.BACKUP_HOUR) - now).total_seconds())
        try:
            await do_backup(owner_ids() if config.BACKUP_TELEGRAM else [])
        except Exception:
            log.exception("backup failed")
        await asyncio.sleep(60)


@dp.message(Command("backup"))
async def cmd_backup(m: Message):
    if m.chat.type != "private" or not is_owner(m.from_user.id):
        return await reply(m, T(lang_of(m.chat.id), "backup_owner_only"))
    await do_backup([m.chat.id])


@dp.message(Command("raion"))
async def cmd_raion(m: Message, command: CommandObject):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    if not await guard(m):
        return
    arg = (command.args or "").strip()
    if not arg:   # без аргументов — выбор кнопками
        text, markup = await raion_entry(sub)
        return await reply(m, text, reply_markup=markup)
    if arg.lower() in ("clear", "-"):
        db.update(m.chat.id, raion=None)
    else:   # ручной фильтр на все области; выбор кнопками сохраняем
        keep = [e for e in places.parse(sub.raion) if e.oblast is not None]
        typed = [places.Entry(None, x.strip()) for x in arg.split(",") if x.strip()]
        db.update(m.chat.id, raion=places.dump(keep + typed))
    await reply(m, describe(db.get(m.chat.id)))


@dp.message(Command("topic"))
async def cmd_topic(m: Message, command: CommandObject):
    """Группа с темами: «/topic» в нужной теме — рассылки туда, «/topic off» — в General."""
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    if not getattr(m.chat, "is_forum", None) or m.chat.type == "private":
        return await reply(m, T(sub.lang, "topic_none"))
    if not await guard(m):
        return
    off = (command.args or "").strip().lower() in OFF_WORDS
    topic = None if off else topic_of(m)
    db.update(m.chat.id, topic=topic)
    await reply(m, T(sub.lang, "topic_set" if topic else "topic_general"))


@dp.message(Command("remind"))
async def cmd_remind(m: Message, command: CommandObject):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    if not await guard(m):
        return
    fields = parse_remind_args(command.args)
    if fields is None:
        return await reply(m, T(sub.lang, "remind_bad"))
    db.update(m.chat.id, **fields)
    await reply(m, remind_line(db.get(m.chat.id)))


def parse_remind_args(args: str | None) -> dict[str, int] | None:
    """«/remind 30» — перед отключением, «/remind 30 15» — и перед включением
    (0 — не предупреждать). None — неверные аргументы."""
    parts = (args or "").replace(",", " ").split()
    try:
        nums = [int(x) for x in parts]
    except ValueError:
        return None
    if not 1 <= len(nums) <= 2 or not all(0 <= n <= 180 for n in nums):  # не assert: python -O
        return None
    return dict(zip(("remind", "remind_up"), nums))


@dp.message(BTN_SVET)
async def btn_svet(m: Message):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    await reply(m, schedule_text(sub), reply_markup=svet_kb(sub))


@dp.message(Command("svet"))
async def cmd_svet(m: Message, command: CommandObject):
    sub = db.get(m.chat.id)
    if not sub:
        return await reply(m, T(None, "need_start"))
    args = (command.args or "").replace(",", " ").split()
    if not args:
        return await reply(m, schedule_text(sub), reply_markup=svet_kb(sub))
    if not await guard(m):
        return
    if args[0] == "clear":
        db.override_clear(m.chat.id)
        return await reply(m, T(sub.lang, "manual_cleared") + "\n" + schedule_text(sub),
                           reply_markup=svet_kb(sub))
    day = datetime.now(TZ).date()
    if args[0].lower() in ("zavtra", "завтра"):
        day += timedelta(days=1)
        args = args[1:]
        if not args:   # «/svet завтра» без интервалов раньше ставил «завтра без відключень»
            return await reply(m, schedule_text(sub), reply_markup=svet_kb(sub))
    if args == ["-"]:
        intervals = []
    else:
        try:
            intervals = power.parse_intervals(args)
        except ValueError as e:
            return await reply(m, T(sub.lang, "bad_interval", x=e))
    db.override_put(m.chat.id, day.isoformat(), intervals)
    await reply(m, "✍️ " + power.fmt_day(day.isoformat(), intervals, sub.lang))


# ---------- кнопки ----------
@dp.callback_query.middleware()
async def cb_errors(handler, c: CallbackQuery, data: dict):
    """Обычные сбои кнопок: без ответа на нажатие кнопка в Telegram «крутится» и молчит."""
    try:
        return await handler(c, data)
    except TelegramBadRequest as e:
        err = str(e).lower()
        if "query is too old" in err or "query id is invalid" in err:   # отвечать уже поздно
            return log.info("кнопка %s: ответ опоздал", c.data)
        if "message is not modified" in err:                            # двойное нажатие
            return await c.answer()
        if "message can't be edited" not in err and "message to edit not found" not in err:
            raise
    except AttributeError:
        if not isinstance(c.message, InaccessibleMessage):
            raise
    # сообщение слишком старое или удалено — изменить его Telegram не даёт
    await c.answer(T(lang_of(c.message.chat.id), "old_button"), show_alert=True)


@dp.message(F.migrate_to_chat_id)
async def on_migrate(m: Message):
    move_chat(m.chat.id, m.migrate_to_chat_id)


async def cb_guard(c: CallbackQuery) -> bool:
    if await is_admin(c.message.chat.id, c.message.chat.type, c.from_user.id):
        return True
    await c.answer(T(lang_of(c.message.chat.id), "admins_only_short"), show_alert=True)
    return False


@dp.callback_query(F.data.startswith("set:"))
async def cb_set(c: CallbackQuery):
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    lang = sub.lang if sub else None
    if not sub or (c.data == "set:ob" and not sub.oblasts):
        await c.message.edit_text(oblast_prompt(lang),
                                  reply_markup=oblast_kb(sub.oblasts if sub else [], lang, "s" if sub else ""))
    elif c.data in ("set:ob", "set:rn"):   # set:rn — старые сообщения с кнопкой «Райони»
        text, markup = raion_home(sub)
        await c.message.edit_text(text, reply_markup=markup)
    elif c.data == "set:lg":
        await c.message.edit_text(T(None, "lang_pick"), reply_markup=lang_kb("s"))
    elif c.data == "set:rm":
        text, markup = remind_home(sub)
        await c.message.edit_text(text, reply_markup=markup)
    elif c.data == "set:sm":
        await c.message.edit_text(summary_prompt(sub), reply_markup=summary_kb(lang))
    elif c.data == "set:qt":
        await c.message.edit_text(quiet_prompt(sub), reply_markup=quiet_kb(lang))
    elif c.data == "set:ty":
        await c.message.edit_text(T(lang, "types_prompt"), reply_markup=types_kb(sub))
    else:
        text, markup = power_entry(sub)
        await c.message.edit_text(text, reply_markup=markup)
    await c.answer()


@dp.callback_query(F.data == "svet:clr")
async def cb_svet_clear(c: CallbackQuery):
    """Кнопка под графиком: убрать ручные правки /svet (как /svet clear)."""
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    if not sub:
        return await c.answer(T(None, "need_start"), show_alert=True)
    db.override_clear(sub.chat_id)
    try:
        await c.message.edit_text(T(sub.lang, "manual_cleared") + "\n" + schedule_text(sub),
                                  reply_markup=svet_kb(sub))
    except TelegramBadRequest:
        pass
    await c.answer()


@dp.callback_query(F.data.startswith("stop:"))
async def cb_stop(c: CallbackQuery):
    """⚙️ → 🔕 Відписатися: сначала подтверждение, потом то же, что /stop."""
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    if not sub:
        return await c.answer(T(None, "need_start"), show_alert=True)
    lang = sub.lang
    if c.data == "stop:ask":
        await c.message.edit_text(T(lang, "stop_ask"), reply_markup=kb(
            [[(T(lang, "stop_yes"), "stop:yes"), (T(lang, "rn_back_btn"), "stop:no")]]))
    elif c.data == "stop:yes":
        db.delete(sub.chat_id)
        await c.message.edit_text(T(lang, "unsubscribed"))
    else:
        await show_settings(c)
    await c.answer()


@dp.callback_query(F.data.startswith("all:"))
async def cb_all_queues(c: CallbackQuery):
    sub = db.get(c.message.chat.id)
    parts = c.data.split(":")[1:]
    # старые сообщения: «all:0» — главная область чата
    src = parts[0] if len(parts) > 1 else (sub.main_power if sub else None)
    if not sub or src not in POWER_SOURCES:
        return await c.answer(T(sub.lang if sub else None, "need_provider_settings"), show_alert=True)
    offset = 1 if parts[-1] == "1" else 0
    other = (T(sub.lang, "tomorrow_btn"), f"all:{src}:1") if offset == 0 else \
        (T(sub.lang, "today_btn"), f"all:{src}:0")
    try:
        await c.message.edit_text(all_queues_text(sub, src, offset), reply_markup=kb([[other]]))
    except TelegramBadRequest:  # текст не изменился
        pass
    await c.answer()


async def show_settings(c: CallbackQuery) -> Sub | None:
    """Экран настроек. None — чат отписался (/stop), а кнопка осталась в старом сообщении."""
    sub = db.get(c.message.chat.id)
    if not sub:
        await c.answer(T(None, "need_start"), show_alert=True)
        return None
    await c.message.edit_text(describe(sub), reply_markup=settings_kb(is_owner(c.from_user.id), sub.lang))
    return sub


def remind_lead(lang: str | None, n: int) -> str:
    return T(lang, "remind_lead", n=n) if n else T(lang, "remind_no")


def remind_line(sub: Sub) -> str:
    """Строка в /settings: оба предупреждения."""
    lang = sub.lang
    if not sub.remind and not sub.remind_back:
        return T(lang, "d_remind_off")
    return T(lang, "d_remind2", off=remind_lead(lang, sub.remind), on=remind_lead(lang, sub.remind_back))


def remind_home(sub: Sub) -> tuple[str, InlineKeyboardMarkup]:
    """⚙ → ⏰ Нагадування: два подменю — перед отключением и перед включением."""
    lang = sub.lang
    off, on = remind_lead(lang, sub.remind), remind_lead(lang, sub.remind_back)
    text = T(lang, "remind_home", off=off, on=on)
    return text, kb([[(T(lang, "remind_off_btn", x=off), "rm:o")],
                     [(T(lang, "remind_on_btn", x=on), "rm:u")],
                     [(T(lang, "rn_back_btn"), "rm:b")]])


def remind_menu(sub: Sub, kind: str) -> tuple[str, InlineKeyboardMarkup]:
    """Подменю выбора минут: kind "o" — перед отключением, "u" — перед включением."""
    lang = sub.lang
    cur = sub.remind if kind == "o" else sub.remind_back
    now = T(lang, "remind_now", n=cur) if cur else T(lang, "remind_now_off")
    text = T(lang, "remind_ask_off" if kind == "o" else "remind_ask_on") + "\n" + now
    rows = [[(("✅ " if n == cur else "") +
              (T(lang, "off_btn") if n == 0 else T(lang, "remind_min", n=n)), f"rm:{kind}:{n}") for n in row]
            for row in REMIND_CHOICES]
    rows.append([(T(lang, "rn_back_btn"), "rm:h")])
    return text, kb(rows)


@dp.callback_query(F.data.startswith("rm:"))
async def cb_remind(c: CallbackQuery):
    if not await cb_guard(c):
        return
    parts = c.data.split(":")
    if c.data == "rm:b" or (len(parts) == 2 and parts[1].isdigit()):
        if len(parts) == 2 and parts[1].isdigit():   # «rm:30» из старых сообщений — перед отключением
            db.update(c.message.chat.id, remind=int(parts[1]))
        sub = await show_settings(c)
        if sub:
            await c.answer()
        return
    sub = db.get(c.message.chat.id)
    if not sub:
        return await c.answer(T(None, "need_start"), show_alert=True)
    note = None
    if len(parts) == 3 and parts[1] in ("o", "u") and parts[2].isdigit():
        n = int(parts[2])
        db.update(c.message.chat.id, **{"remind" if parts[1] == "o" else "remind_up": n})
        sub = db.get(c.message.chat.id)
        key = "remind_off_cb" if parts[1] == "o" else "remind_on_cb"
        note = T(sub.lang, key, x=remind_lead(sub.lang, n))
    if c.data in ("rm:o", "rm:u"):
        text, markup = remind_menu(sub, parts[1])
    else:   # rm:h, выбор минут и «rm:on» (переключатель из старых сообщений) — экран двух подменю
        text, markup = remind_home(sub)
    try:
        await c.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:   # текст не изменился
        pass
    await c.answer(note)


@dp.callback_query(F.data.startswith("sm:") | F.data.startswith("qt:"))
async def cb_summary_quiet(c: CallbackQuery):
    if not await cb_guard(c):
        return
    kind, value = c.data[:2], c.data[3:]
    ok = SUMMARY_CHOICES if kind == "sm" else QUIET_CHOICES
    value = value if value in ok else None
    lang = lang_of(c.message.chat.id)
    if kind == "sm":
        db.update(c.message.chat.id, summary=value)
        note = T(lang, "summary_cb", x=value) if value else T(lang, "summary_cb_off")
    else:
        db.update(c.message.chat.id, quiet=value)
        note = T(lang, "quiet_cb", x=quiet_label(value)) if value else T(lang, "quiet_cb_off")
    if await show_settings(c):
        await c.answer(note)


@dp.callback_query(F.data.startswith("ty:"))
async def cb_types(c: CallbackQuery):
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    if not sub:
        return await c.answer(T(None, "need_start"), show_alert=True)
    typ = c.data[3:]
    if typ == "done":
        await show_settings(c)
        return await c.answer()
    if typ not in alerts.ALERT_TYPES:
        return await c.answer()
    muted = sub.muted ^ {typ}
    value = ",".join(t for t in alerts.ALERT_TYPES if t in muted) or None
    db.update(sub.chat_id, mute=value)
    sub.mute = value
    try:
        await c.message.edit_reply_markup(reply_markup=types_kb(sub))
    except TelegramBadRequest:   # кнопки не изменились (двойное нажатие)
        pass
    await c.answer(T(sub.lang, "type_off" if typ in muted else "type_on", x=type_name(typ, sub.lang)))


# ---------- выбор районов и громад кнопками ----------
HROMADA_PAGE = 20
_tree: tuple[int, places.Tree] | None = None   # (id справочника ukrainealarm, дерево)


async def region_tree() -> places.Tree | None:
    """Области -> районы -> громады из справочника ukrainealarm (кэш на сутки).
    Последнее удачное дерево храним в базе — на случай, если API недоступно."""
    global _tree
    try:
        regions = await ukrainealarm.fetch_regions(http, config.UKRAINEALARM_TOKEN)
    except Exception as e:  # noqa: BLE001
        log.warning("справочник районов не загрузился: %s", alerts.err_text(e))
        if _tree:
            return _tree[1]
        saved = db.setting("regions_tree")
        return json.loads(saved) if saved else None
    if not _tree or _tree[0] != id(regions):
        tree = places.build_tree(regions, OBLASTS)
        _tree = (id(regions), tree)
        if tree:
            db.set_setting("regions_tree", json.dumps(tree, ensure_ascii=False))
    return _tree[1]


def hromada_btn(name: str) -> str:
    return places.short(name).removesuffix(" громада")


def raion_home(sub: Sub) -> tuple[str, InlineKeyboardMarkup]:
    lang = sub.lang
    rows = []
    for o in sub.oblasts:
        names = [places.short(e.hromada or e.raion) for e in places.selected(sub.raion, o)]
        rows.append([(i18n.oblast_btn(o, lang) + ": " + (", ".join(names) or T(lang, "whole_oblast")),
                      f"rn:o:{OBLASTS.index(o)}")])
    rows.append([(T(lang, "rn_oblasts_btn"), "rn:ob")])
    if sub.raion:
        rows.append([(T(lang, "rn_clear_all_btn"), "rn:clear")])
    rows.append([(T(lang, "done_btn"), "rn:back")])
    return T(lang, "rn_home", n=MAX_OBLASTS) + typed_note(sub), kb(rows)


def typed_note(sub: Sub) -> str:
    typed = [e.raion for e in places.parse(sub.raion) if e.oblast is None]
    return "\n\n" + T(sub.lang, "rn_typed", x=", ".join(typed)) if typed else ""


def raion_oblast(sub: Sub, tree: places.Tree, oi: int) -> tuple[str, InlineKeyboardMarkup]:
    lang, ob = sub.lang, OBLASTS[oi]
    back = (T(lang, "rn_back_btn"), "rn:home")
    raions = places.raion_list(tree, ob)
    if not raions:
        return T(lang, "rn_no_raions", oblast=i18n.oblast(ob, lang)), kb([[back]])
    sel = places.selected(sub.raion, ob)
    rows = []
    for ri, r in enumerate(raions):
        whole = places.Entry(ob, r) in sel
        n = sum(1 for e in sel if e.raion == r and e.hromada)
        mark = "✅ " if whole else ("🔹 " if n else "")
        rows.append([(mark + (r or T(lang, "rn_loose")) + (f" ({n})" if n and not whole else ""),
                      f"rn:r:{oi}:{ri}:0")])
    if sel:
        rows.append([(T(lang, "rn_oblast_clear_btn"), f"rn:c:{oi}")])
    rows.append([back])
    now = ", ".join(places.short(e.hromada or e.raion) for e in sel) or T(lang, "whole_oblast")
    return T(lang, "rn_oblast", oblast=i18n.oblast(ob, lang), x=now) + typed_note(sub), kb(rows)


def raion_hromadas(sub: Sub, tree: places.Tree, oi: int, ri: int,
                   page: int) -> tuple[str, InlineKeyboardMarkup]:
    lang, ob = sub.lang, OBLASTS[oi]
    r = places.raion_list(tree, ob)[ri]
    hs = tree[ob][r]
    pages = max(1, -(-len(hs) // HROMADA_PAGE))
    page = min(max(page, 0), pages - 1)
    sel = places.selected(sub.raion, ob)
    whole = bool(r) and places.Entry(ob, r) in sel
    rows = []
    if r:
        rows.append([(("✅ " if whole else "▫️ ") + T(lang, "rn_whole_raion_btn"), f"rn:t:{oi}:{ri}:{page}")])
    start = page * HROMADA_PAGE
    btns = [(("✅ " if whole or places.Entry(ob, r, h) in sel else "") + hromada_btn(h),
             f"rn:h:{oi}:{ri}:{hi}:{page}")
            for hi, h in enumerate(hs[start:start + HROMADA_PAGE], start)]
    rows += chunk(btns, 2)
    if pages > 1:
        nav = [("◀️", f"rn:r:{oi}:{ri}:{page - 1}")] if page > 0 else []
        nav.append((f"{page + 1}/{pages}", "rn:x"))
        if page < pages - 1:
            nav.append(("▶️", f"rn:r:{oi}:{ri}:{page + 1}"))
        rows.append(nav)
    rows.append([(T(lang, "rn_back_btn"), f"rn:o:{oi}")])
    key = "rn_raion_whole" if whole else ("rn_raion" if r else "rn_loose_text")
    return T(lang, key, raion=r, oblast=i18n.oblast(ob, lang)), kb(rows)


async def raion_entry(sub: Sub) -> tuple[str, InlineKeyboardMarkup]:
    """Экран «Області й райони»; без областей — сразу выбор областей."""
    if not sub.oblasts:
        return oblast_prompt(sub.lang), oblast_kb([], sub.lang, "s")
    return raion_home(sub)


@dp.callback_query(F.data.startswith("rn:"))
async def cb_raion(c: CallbackQuery):
    parts = c.data.split(":")[1:]
    if parts[0] == "x":   # номер страницы
        return await c.answer()
    if not await cb_guard(c):
        return
    chat_id = c.message.chat.id
    sub = db.get(chat_id)
    if not sub:
        return await c.answer(T(None, "need_start"), show_alert=True)
    lang, act = sub.lang, parts[0]
    note = None
    if act == "back":
        if await show_settings(c):
            await c.answer()
        return
    if act == "clear":
        db.update(chat_id, raion=None)
        sub = db.get(chat_id)
        text, markup = await raion_entry(sub)
        note = T(lang, "whole_oblast_btn")
    elif act == "home":
        text, markup = raion_home(sub)
    elif act == "ob":
        text, markup = oblast_prompt(lang), oblast_kb(sub.oblasts, lang, "s")
    else:
        nums = [int(x) for x in parts[1:]]
        oi = nums[0]
        if not 0 <= oi < len(OBLASTS) or OBLASTS[oi] not in sub.oblasts:
            text, markup = await raion_entry(sub)
        else:
            ob = OBLASTS[oi]
            tree = await region_tree()
            if tree is None:
                return await c.answer(T(lang, "rn_no_tree"), show_alert=True)
            sub = db.get(chat_id)   # пока грузился справочник, могли нажать другую кнопку
            if not sub:
                return await c.answer(T(None, "need_start"), show_alert=True)
            raions = places.raion_list(tree, ob)
            if act in ("r", "t", "h") and not nums[1] < len(raions):
                act = "o"   # справочник обновился — назад к списку районов
            if act == "c":
                db.update(chat_id, raion=places.clear_oblast(sub.raion, ob))
            elif act == "t":
                r = raions[nums[1]]
                # весь район вместо отдельных громад этого района
                rest = [e for e in places.parse(sub.raion)
                        if not (e.oblast == ob and e.raion == r and e.hromada)]
                db.update(chat_id, raion=places.toggle(places.dump(rest), ob, r))
            elif act == "h":
                r = raions[nums[1]]
                hs = tree[ob][r]
                if nums[2] >= len(hs):
                    act = "r"
                elif r and places.Entry(ob, r) in places.selected(sub.raion, ob):
                    return await c.answer(T(lang, "rn_whole_selected"), show_alert=True)
                else:
                    db.update(chat_id, raion=places.toggle(sub.raion, ob, r, hs[nums[2]]))
            sub = db.get(chat_id)
            if act in ("o", "c"):
                text, markup = raion_oblast(sub, tree, oi)
            else:
                text, markup = raion_hromadas(sub, tree, oi, nums[1], nums[-1])
    try:
        await c.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:   # текст и кнопки не изменились
        pass
    await c.answer(note)


@dp.callback_query(F.data.startswith("ob:"))
async def cb_oblast(c: CallbackQuery):
    if not await cb_guard(c):
        return
    oblast = OBLASTS[int(c.data[3:])]
    chat = c.message.chat
    sub = db.ensure(chat.id, chat.title or chat.full_name)
    sel, lang = sub.oblasts, sub.lang
    if oblast in sel:
        sel.remove(oblast)
    elif len(sel) >= MAX_OBLASTS:
        return await c.answer(T(lang, "max_oblasts", n=MAX_OBLASTS), show_alert=True)
    else:
        sel.append(oblast)
    db.update(chat.id, oblast=",".join(sel) or None,
              raion=places.keep_oblasts(sub.raion, sel) if sel else None)
    where = "s" if c.message.reply_markup and any(
        b.callback_data == "obd:s" for row in c.message.reply_markup.inline_keyboard for b in row) else ""
    await c.message.edit_reply_markup(reply_markup=oblast_kb(sel, lang, where))
    await c.answer(T(lang, "added" if oblast in sel else "removed", x=i18n.oblast(oblast, lang)))


@dp.callback_query(F.data.startswith("obd"))
async def cb_oblast_done(c: CallbackQuery):
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    if not sub or not sub.oblasts:
        return await c.answer(T(sub.lang if sub else None, "pick_oblast"), show_alert=True)
    if c.data == "obd:s":   # из настроек — назад к областям и районам
        text, markup = raion_home(sub)
        await c.message.edit_text(text, reply_markup=markup)
        return await c.answer()
    names = ", ".join(i18n.oblast(o, sub.lang) for o in sub.oblasts)
    text, markup = power_entry(sub)
    await c.message.edit_text(f"📍 {names}\n\n" + text, reply_markup=markup)
    await c.answer()


async def source_queues(src: str, refresh: bool = True) -> list[str]:
    """Очереди поставщика (загружаем источник, если ещё не загружен или refresh)."""
    if refresh or src not in source_cache:
        try:
            # Если источником уже кто-то пользуется, кнопки только обновляют список
            # очередей. Раньше они записывали новый график в базу, и power_loop потом
            # не видел изменений — уведомление «графік оновлено» не приходило никому.
            await refresh_source(src, store=src not in db.used_sources() or not sched_known(src))
        except Exception as e:  # noqa: BLE001
            log.warning("source %s: %s", src, e)
    return sorted(source_cache.get(src, ({}, ""))[0], key=power.queue_sort_key)


def queue_screen(sub: Sub, src: str, queues: list[str]) -> tuple[str, InlineKeyboardMarkup]:
    lang = sub.lang
    head = f"📍 {power_oblast(src, lang)}\n" if len(sub.powers) > 1 else ""
    return (head + T(lang, "queue_prompt", name=power_name(src), n=MAX_QUEUES),
            queue_kb(src, queues or sub.queues_of(src), sub.queues_of(src), lang))


async def finish_power(c: CallbackQuery, sub: Sub):
    await c.message.edit_text(T(sub.lang, "done") + "\n\n" + describe(sub) + "\n\n" + schedule_text(sub),
                              reply_markup=svet_kb(sub))
    await reply(c.message, T(sub.lang, "menu_below"))


async def edit(c: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None):
    try:
        await c.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:   # текст и кнопки не изменились
        pass


@dp.callback_query(F.data.startswith("pw:"))
async def cb_power(c: CallbackQuery):
    """Графики света: pw:home, pw:add, pw:all, pw:k:<src> (добавить область), pw:o:<src>
    (очереди области), pw:rm:<src>, pw:-, pw:done. Старые кнопки: pw:<src>, pw:*."""
    if not await cb_guard(c):
        return
    chat_id = c.message.chat.id
    sub = db.get(chat_id) or db.ensure(chat_id, c.message.chat.title)
    lang = sub.lang
    act, _, src = c.data[3:].partition(":")
    if act in POWER_SOURCES:   # кнопка старого вида pw:<src>
        act, src = "k", act
    if act == "*":
        act = "all"
    pq = sub.power_queues
    if act in ("add", "all"):
        await edit(c, *power_add(sub, act == "all"))
        return await c.answer()
    if act == "-":
        db.update(chat_id, power=None, queue=None)
        await c.message.edit_text(T(lang, "done") + "\n\n" + describe(db.get(chat_id)))
        await reply(c.message, T(lang, "menu_below"))
        return await c.answer()
    if act == "done":
        empty = [s for s, qs in pq.items() if not qs]
        if empty:
            return await c.answer(T(lang, "pick_queue_for", x=power_oblast(empty[0], lang)), show_alert=True)
        await finish_power(c, sub)
        return await c.answer()
    if act == "rm" and src in pq:
        del pq[src]
        db.update(chat_id, **power_fields(pq))
        sub = db.get(chat_id)
        await edit(c, *power_entry(sub))
        return await c.answer(T(lang, "removed", x=power_oblast(src, lang)))
    if act in ("k", "o") and src in POWER_SOURCES:
        if src not in pq and len(pq) >= MAX_POWER:
            return await c.answer(T(lang, "max_power", n=MAX_POWER), show_alert=True)
        await c.answer(T(lang, "loading"))
        queues = await source_queues(src, refresh=act == "k" or src not in source_cache)
        sub = db.get(chat_id)   # пока грузился источник, могли нажать другую кнопку
        if not sub:
            return
        pq = sub.power_queues
        if src not in pq and len(pq) >= MAX_POWER:
            return await edit(c, *power_home(sub))
        if not queues and src not in pq:
            back = [[(T(lang, "rn_back_btn"), "pw:home" if pq else "pw:add")]]
            return await edit(c, T(lang, "load_failed"), kb(back))
        if src not in pq:
            pq[src] = []
            db.update(chat_id, **power_fields(pq))
        else:   # очереди, которых больше нет у поставщика, убираем
            keep = [q for q in pq[src] if q in queues] if queues else pq[src]
            if keep != pq[src]:
                pq[src] = keep
                db.update(chat_id, **power_fields(pq))
        return await edit(c, *queue_screen(db.get(chat_id), src, queues))
    await edit(c, *power_entry(sub))   # pw:home и всё непонятное
    await c.answer()


@dp.callback_query(F.data.startswith("q:"))
async def cb_queue(c: CallbackQuery):
    if not await cb_guard(c):
        return
    chat_id = c.message.chat.id
    sub = db.get(chat_id)
    lang = sub.lang if sub else None
    src, _, q = c.data[2:].rpartition(":")
    src = src or (sub.main_power if sub else None)   # старая кнопка «q:1.1» — главная область
    pq = sub.power_queues if sub else {}
    if src not in pq:
        return await c.answer(T(lang, "need_provider"), show_alert=True)
    sel = pq[src]
    if q in sel:
        sel.remove(q)
    elif len(sel) >= MAX_QUEUES:
        return await c.answer(T(lang, "max_queues", n=MAX_QUEUES), show_alert=True)
    else:
        sel.append(q)
    sel.sort(key=power.queue_sort_key)
    db.update(chat_id, **power_fields(pq))
    queues = await source_queues(src, refresh=False) or sel
    await c.message.edit_reply_markup(reply_markup=queue_kb(src, queues, sel, lang))
    await c.answer(T(lang, "added" if q in sel else "removed", x=q))


@dp.callback_query(F.data.startswith("qd"))
async def cb_queue_done(c: CallbackQuery):
    if not await cb_guard(c):
        return
    sub = db.get(c.message.chat.id)
    lang = sub.lang if sub else None
    src = c.data[3:] or (sub.main_power if sub else None)   # «qd» — старая кнопка
    if not sub or not sub.queues_of(src or ""):
        return await c.answer(T(lang, "pick_queue"), show_alert=True)
    if c.data == "qd":
        await finish_power(c, sub)
    else:   # к списку областей: можно добавить ещё одну или нажать «Готово»
        await edit(c, *power_home(sub))
    await c.answer()


# ---------- проверка связи ----------
# источник тревог, который сейчас не опрашивается, спрашиваем заново не чаще этого
# (ключ ukrainealarm пускает ~1 запрос в минуту — для него реже)
PING_REUSE = {"ukrainealarm": 300}
PING_REUSE_DEFAULT = 60
# цикл «завис», если не делал оборот дольше: период × 2 + минута (у напоминаний и
# сводки период с запасом — большая рассылка идёт внутри оборота)
LOOP_PERIOD = {"alerts": lambda: alerts.poll_seconds(), "reminder": lambda: 150,
               "summary": lambda: 150, "power": lambda: config.POWER_POLL_SECONDS + 300}
_check_lock = asyncio.Lock()


async def ping_telegram() -> health.Probe:
    t0 = time.perf_counter()
    try:
        await bot.get_me(request_timeout=10)
    except Exception as e:  # noqa: BLE001
        return health.failed(t0, e)
    return health.passed(t0)


async def alert_source_probe(src: str, now: datetime) -> health.Probe | None:
    """Текущий источник — последний опрос из alerts_loop (без лишнего запроса);
    остальные — свежий запрос, если давно не спрашивали."""
    p = alerts.probes.get(src)
    if src == alerts.current_source() and p is not None:
        return p
    if health.fresh(p, now, PING_REUSE.get(src, PING_REUSE_DEFAULT)):
        return p
    return await alerts.ping(http, src)


def host_uptime() -> float | None:
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def next_broadcast(now: datetime) -> tuple[int, datetime | None]:
    """(чатов, ближайшее напоминание или утренняя сводка)."""
    subs = db.all()
    best = None
    since = (now.date() - timedelta(days=1)).isoformat()
    for sub in subs:
        cands = [health.next_summary(sub.summary, now)]
        if sub.remind or sub.remind_back:
            cands += [health.next_reminder(by_day, now, sub.remind, sub.remind_back)
                      for (src, _), by_day in db.schedules_for(sub, since).items() if not is_static(src)]
        for t in cands:
            if t and (best is None or t < best):
                best = t
    return len(subs), best


async def check_text(lang: str | None) -> str:
    async with _check_lock:   # одновременные нажатия не множат запросы к источникам
        now = datetime.now(TZ)
        chain = list(config.ALERTS_CHAIN)
        tg, *src_probes = await asyncio.gather(ping_telegram(),
                                               *(alert_source_probe(s, now) for s in chain))
    now = datetime.now(TZ)
    marks: list[str] = []
    out: list[str] = []

    def add(mark: str, line: str, sink: list[str]):
        marks.append(mark)
        sink.append(f"{mark} {line}")

    # сервер и Telegram
    top: list[str] = []
    up = health.fmt_uptime(time.monotonic() - STARTED, lang)
    host = host_uptime()
    add(health.GREEN, T(lang, "hc_server_host", x=up, y=health.fmt_uptime(host, lang)) if host
        else T(lang, "hc_server", x=up), top)
    utc = now.astimezone(ZoneInfo("UTC"))
    top.append(T(lang, "hc_time", utc=f"{utc:%H:%M:%S}", kyiv=f"{now:%H:%M:%S}", date=f"{now:%d.%m.%Y}"))
    if tg.ok:
        add(health.YELLOW if tg.ms >= health.TG_SLOW_MS else health.GREEN,
            T(lang, "hc_telegram", ms=tg.ms), top)
    else:
        add(health.RED, T(lang, "hc_telegram_err", x=tg.err), top)
    out.append("\n".join(top))

    # источники тревог
    cur = alerts.current_source()
    block = [T(lang, "hc_alerts_head", x=alerts.source_name(cur, lang))]
    for src, p in zip(chain, src_probes):
        stale = 3 * alerts.poll_seconds() + 30 if src == cur else None
        add(*health.probe_line(alerts.source_name(src, lang), p, now, lang, stale), block)
    out.append("\n".join(block))

    # источники графиков света, которые выбраны хоть в одном чате
    used = sorted(db.used_sources() & POWER_SOURCES.keys(), key=lambda s: POWER_SOURCES[s][0])
    if used:
        block = [T(lang, "hc_power_head")]
        for src in used:
            add(*health.power_line(POWER_SOURCES[src][0], power_probe.get(src), power_problem.get(src),
                                   power_updated_at.get(src), power_ok_at.get(src), now, lang), block)
        out.append("\n".join(block))

    # рассылки: фоновые циклы живы + ближайшая
    stuck = [T(lang, f"hc_loop_{name}") for name in stuck_loops()]
    if stuck:
        add(health.RED, T(lang, "hc_send_bad", x=", ".join(stuck)), out)
    else:
        n, nxt = next_broadcast(now)
        line = T(lang, "hc_send_ok", n=n)
        if nxt:
            line += T(lang, "hc_send_next", x=f"{nxt:%d.%m %H:%M}")
        add(health.GREEN, line, out)

    out.append(health.fmt_version(config.BOT_VERSION, config.BOT_BUILD_DATE, lang))
    return health.title(marks, lang) + "\n\n" + "\n\n".join(out)


def check_kb(lang: str | None) -> InlineKeyboardMarkup:
    return kb([[(T(lang, "hc_again"), "hc:again")], [(T(lang, "test_btn"), "nt:run")]])


# ---------- тестовое уведомление ----------
TEST_DELAY = 10      # секунд до теста: успеть свернуть Telegram (в открытом чате звука нет)
TEST_EVERY = 60      # не чаще раза в минуту на чат
_test_at: dict[int, float] = {}


def test_text(sub: Sub | None, now: datetime) -> str:
    lang = sub.lang if sub else None
    lines = [T(lang, "test_msg")]
    if sub and sub.quiet:
        key = "test_quiet_now" if digest.in_quiet(sub.quiet, now) else "test_quiet"
        lines.append(T(lang, key, x=quiet_label(sub.quiet)))
    if sub and not sub.oblasts:
        lines.append(T(lang, "test_no_oblast"))
    if sub and sub.muted:
        lines.append(T(lang, "d_muted", x=", ".join(type_name(t, lang) for t in alerts.ALERT_TYPES
                                                     if t in sub.muted)))
    return "\n\n".join(lines)


def test_allowed(chat_id: int, mono: float | None = None) -> bool:
    mono = time.monotonic() if mono is None else mono
    if mono - _test_at.get(chat_id, -TEST_EVERY) < TEST_EVERY:
        return False
    _test_at[chat_id] = mono
    return True


async def send_test(chat_id: int, topic: int | None):
    """Через TEST_DELAY с — сообщение со звуком (как начало тревоги, даже в тихие часы)."""
    await asyncio.sleep(TEST_DELAY)
    text = test_text(db.get(chat_id), datetime.now(TZ))
    app_feed(chat_id, text, kind="alert", test=True)   # и push в приложение — как тревога (громкий канал)
    try:
        await bot.send_message(chat_id, text, message_thread_id=topic, disable_notification=False)
    except Exception as e:  # noqa: BLE001
        log.warning("test notification to %s: %s", chat_id, e)


def start_test(chat_id: int, topic: int | None):
    bg(send_test(chat_id, topic))


@dp.message(Command("test"))
async def cmd_test(m: Message):
    lang = lang_of(m.chat.id)
    if not test_allowed(m.chat.id):
        return await reply(m, T(lang, "test_busy"))
    await reply(m, T(lang, "test_wait", n=TEST_DELAY))
    start_test(m.chat.id, topic_of(m))


@dp.callback_query(F.data == "nt:run")
async def cb_test(c: CallbackQuery):
    lang = lang_of(c.message.chat.id)
    if not test_allowed(c.message.chat.id):
        return await c.answer(T(lang, "test_busy"), show_alert=True)
    await c.answer(T(lang, "test_cb", n=TEST_DELAY), show_alert=True)
    start_test(c.message.chat.id, topic_of(c.message))


@dp.message(Command("ping"))
@dp.message(Command("check"))
async def cmd_ping(m: Message):
    lang = lang_of(m.chat.id)
    await reply(m, await check_text(lang), reply_markup=check_kb(lang))


@dp.callback_query(F.data.startswith("hc:"))
async def cb_check(c: CallbackQuery):
    lang = lang_of(c.message.chat.id)
    await c.answer(T(lang, "hc_checking"))
    text = await check_text(lang)
    try:
        await c.message.edit_text(text, reply_markup=check_kb(lang))
    except TelegramBadRequest:   # текст не изменился
        pass


# ---------- Android-приложение (/app) ----------
async def delete_later(chat_id: int, message_id: int, due: float):
    """Удалить сообщение бота в момент due. Очередь лежит в базе (DB.del_queue): если бот
    перезапустился раньше (деплой), resume_deletes при запуске доделает удаление."""
    await asyncio.sleep(max(0.0, due - time.time()))
    try:
        await bot.delete_message(chat_id, message_id)
    except Exception as e:  # noqa: BLE001 — уже удалено руками, старше 48 ч и т. п.
        log.info("не удалось удалить сообщение %s в %s: %s", message_id, chat_id, e)
    db.del_done(chat_id, message_id)


def schedule_delete(chat_id: int, message_id: int, due: float):
    bg(delete_later(chat_id, message_id, due))


def app_linked(chat_id: int, message_id: int):
    """Телефон обменял токен из QR (POST /api/v1/link): сообщение с QR удаляем сразу,
    не дожидаясь 5 минут. Запись в очереди удалений снимет delete_later."""
    schedule_delete(chat_id, message_id, time.time())


def app_logout(dev: dict):
    """Телефон сам вышел из аккаунта (POST /api/v1/logout): сообщить в чат, как после /app revoke."""
    chat_id = dev["chat_id"]
    if not db.app_devices(chat_id):
        app_chats.discard(chat_id)
    log.info("телефон чата %s вышел из аккаунта", chat_id)
    bg_send(chat_id, T(lang_of(chat_id), "app_logout", name=dev["name"]))


def bg_send(chat_id: int, text: str):
    """Сообщение из запроса приложения — в фоне: ответ телефону Telegram не ждёт."""
    bg(send(chat_id, text), out=True)


def resume_deletes():
    for chat_id, message_id, due in db.del_queue():
        schedule_delete(chat_id, message_id, due)


def app_list_text(chat_id: int, lang: str | None) -> str:
    devs = db.app_devices(chat_id)
    if not devs:
        return T(lang, "app_list_empty")
    lines = [T(lang, "app_list_head")]
    for d in devs:
        seen = (T(lang, "app_seen", x=f"{datetime.fromtimestamp(d['last_seen'], TZ):%d.%m %H:%M}")
                if d["last_seen"] else T(lang, "app_never"))
        mark = (" 🔔" if d["fcm"] else "") + (T(lang, "app_full_mark") if d["level"] == "full" else "")
        lines.append(T(lang, "app_list_item", name=d["name"], mark=mark, seen=seen))
    return "\n".join(lines)


@dp.message(Command("app"))
async def cmd_app(m: Message, command: CommandObject):
    lang = lang_of(m.chat.id)
    if not config.API_PORT:
        return await reply(m, T(lang, "app_off"))
    if not await guard(m):
        return
    if not db.get(m.chat.id):
        return await reply(m, T(lang, "not_set_up"))
    verb, _, rest = (command.args or "").strip().partition(" ")
    verb = verb.lower()
    if verb == "add":
        name = applink.clean_name(rest)
        if not name:
            return await reply(m, T(lang, "app_name_bad"))
        devs = db.app_devices(m.chat.id)
        if len(devs) >= applink.MAX_DEVICES and name not in {d["name"] for d in devs}:
            return await reply(m, T(lang, "app_too_many", n=applink.MAX_DEVICES))
        token = applink.new_token()
        db.app_add(m.chat.id, name, applink.token_hash(token), time.time())
        app_chats.add(m.chat.id)
        uri = applink.link_uri(token, config.API_PUBLIC_URL, config.API_FUNNEL_URL)
        caption = applink.qr_caption(T(lang, "app_qr", name=name, min=applink.QR_TTL // 60),
                                     T(lang, "app_qr_same"), uri)
        msg = await m.answer_photo(BufferedInputFile(applink.qr_png(uri), "app_link.png"),
                                   caption=caption, parse_mode="HTML")
        due = time.time() + applink.QR_TTL
        db.del_add(m.chat.id, msg.message_id, due)
        db.app_qr_msg(m.chat.id, name, msg.message_id)
        schedule_delete(m.chat.id, msg.message_id, due)
        return
    if verb == "list":
        return await reply(m, app_list_text(m.chat.id, lang))
    if verb == "test":
        # пробный push только на телефоны (в Telegram — лишь итог); громкий канал, как тревога
        if fcm is None:
            return await reply(m, T(lang, "app_test_off"))
        n = len(db.app_push_targets(m.chat.id))
        if not n:
            return await reply(m, T(lang, "app_test_none"))
        app_chats.add(m.chat.id)
        app_feed(m.chat.id, T(lang, "app_test_push"), kind="alert", test=True)
        return await reply(m, T(lang, "app_test_sent", n=n))
    if verb in ("full", "read"):
        name = applink.clean_name(rest)
        if name and db.app_level(m.chat.id, name, verb):
            return await reply(m, T(lang, "app_" + verb, name=name))
        return await reply(m, T(lang, "app_not_found", name=rest.strip()))
    if verb == "revoke":
        name = applink.clean_name(rest)
        if name and db.app_revoke(m.chat.id, name):
            if not db.app_devices(m.chat.id):
                app_chats.discard(m.chat.id)
            return await reply(m, T(lang, "app_revoked", name=name))
        return await reply(m, T(lang, "app_not_found", name=rest.strip()))
    await reply(m, T(lang, "app_usage"))


def app_options(lang: str | None) -> dict:
    """Варианты для экрана настроек в приложении — те же, что у кнопок бота."""
    return {
        "oblasts": [{"id": o, "name": i18n.oblast(o, lang)} for o in OBLASTS],
        "power": [{"src": s, "name": power_name(s), "oblast": power_oblast(s, lang)} for s in POWER_SOURCES],
        "remind": [n for row in REMIND_CHOICES for n in row],
        "summary": SUMMARY_CHOICES,
        "quiet": QUIET_CHOICES,
        "types": [{"id": t, "name": type_name(t, lang)} for t in alerts.ALERT_TYPES],
        "max": {"oblasts": MAX_OBLASTS, "power": MAX_POWER, "queues": MAX_QUEUES},
        "raions": True,     # бот отдаёт /raions и принимает выбор районов
    }


async def app_raions(oblast: str) -> list[dict] | None:
    """Районы и громады области для приложения; None — справочник сейчас недоступен."""
    tree = await region_tree()
    if not tree or oblast not in tree:
        return None
    return [{"name": r, "hromadas": [{"name": h, "title": hromada_btn(h)} for h in tree[oblast][r]]}
            for r in places.raion_list(tree, oblast)]


_QUEUE_RE = re.compile(r"^[\w.\-]{1,12}$")


def settings_fields(sub: Sub, body: dict, tree: places.Tree | None = None) -> dict:
    """Изменения из приложения (POST /api/v1/settings) -> поля DB.update.
    Те же ограничения, что у кнопок бота. ValueError("bad_<поле>") — неверное значение."""
    if not isinstance(body, dict):
        raise ValueError("bad_json")
    out: dict = {}
    for key, val in body.items():
        if key == "oblasts":
            if (not isinstance(val, list) or len(val) > MAX_OBLASTS or any(o not in OBLASTS for o in val)
                    or len(set(val)) != len(val)):
                raise ValueError("bad_oblasts")
            out["oblast"] = ",".join(val) or None
            out["raion"] = places.keep_oblasts(sub.raion, val) if val else None
        elif key == "power":
            if not isinstance(val, dict) or len(val) > MAX_POWER:
                raise ValueError("bad_power")
            pq: dict[str, list[str]] = {}
            for src, qs in val.items():
                if (src not in POWER_SOURCES or not isinstance(qs, list) or not 1 <= len(qs) <= MAX_QUEUES
                        or not all(isinstance(q, str) and _QUEUE_RE.match(q) for q in qs)):
                    raise ValueError("bad_power")
                pq[src] = sorted(set(qs), key=power.queue_sort_key)
            out.update(power_fields(pq))
        elif key in ("remind", "remind_up"):
            if type(val) is not int or not 0 <= val <= 180:
                raise ValueError("bad_" + key)
            out[key] = val
        elif key in ("summary", "quiet"):
            if val is None:
                out[key] = None
                continue
            try:
                out[key] = (digest.parse_hhmm if key == "summary" else digest.parse_quiet)(str(val))
            except ValueError:
                raise ValueError("bad_" + key) from None
        elif key == "mute":
            if not isinstance(val, list) or any(t not in alerts.ALERT_TYPES for t in val):
                raise ValueError("bad_mute")
            out["mute"] = ",".join(t for t in alerts.ALERT_TYPES if t in val) or None
        elif key not in ("raions", "raion_typed"):
            raise ValueError("bad_field")
    # районы — после областей: выбирать их можно и у области, добавленной этим же запросом
    if "raions" in body:
        val = body["raions"]
        mine = body.get("oblasts", sub.oblasts)
        if not isinstance(val, dict) or any(o not in mine for o in val):
            raise ValueError("bad_raions")
        for ob, pairs in val.items():
            out["raion"] = places.set_oblast(out.get("raion", sub.raion), ob, pairs, tree)
    if "raion_typed" in body:       # ручной фильтр из приложения можно только убрать
        if body["raion_typed"] != []:
            raise ValueError("bad_raion_typed")
        out["raion"] = places.dump([e for e in places.parse(out.get("raion", sub.raion)) if e.oblast])
    return out


async def app_change(sub: Sub, body: dict, device: str) -> Sub:
    """Изменение настроек из приложения: как кнопками бота, итог — сообщением в чат."""
    tree = await region_tree() if isinstance(body, dict) and body.get("raions") else None
    sub = db.get(sub.chat_id) or sub    # пока грузился справочник, настройки могли поменять в боте
    fields = {k: v for k, v in settings_fields(sub, body, tree).items() if getattr(sub, k) != v}
    if not fields:      # в том числе повтор уже выполненного запроса: второго сообщения нет
        return sub
    db.update(sub.chat_id, **fields)
    new = db.get(sub.chat_id)
    log.info("настройки чата %s изменены из приложения (%s): %s", sub.chat_id, device, ", ".join(body))
    bg_send(sub.chat_id, T(new.lang, "app_changed", name=device) + "\n\n" + describe(new))
    return new


def app_svet(sub: Sub, body: dict, device: str) -> None:
    """Ручная правка графика из приложения, как /svet: {"day": "2026-12-22", "intervals": [["18:00", "20:00"]]}.
    intervals: [] — отключений не будет, null — убрать правку этого дня. ValueError — неверное значение."""
    if not isinstance(body, dict):
        raise ValueError("bad_json")
    day, val = body.get("day"), body.get("intervals", "")
    today = datetime.now(TZ).date()
    if day not in (today.isoformat(), (today + timedelta(days=1)).isoformat()):
        raise ValueError("bad_day")
    before = db.overrides(sub.chat_id).get(day)
    name = f"{date.fromisoformat(day):%d.%m}"
    if val is None:
        if before is None:      # повтор уже выполненного запроса
            return
        db.override_clear(sub.chat_id, day)
        text = T(sub.lang, "app_svet_off", name=device, day=name)
    else:
        if (not isinstance(val, list) or len(val) > 24
                or not all(isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p) for p in val)):
            raise ValueError("bad_intervals")
        try:
            intervals = power.parse_intervals([f"{a}-{b}" for a, b in val])
        except ValueError:
            raise ValueError("bad_intervals") from None
        if intervals == before:
            return
        db.override_put(sub.chat_id, day, intervals)
        text = T(sub.lang, "app_svet", name=device) + "\n✍️ " + power.fmt_day(day, intervals, sub.lang)
    log.info("график чата %s исправлен из приложения (%s): %s", sub.chat_id, device, day)
    bg_send(sub.chat_id, text)


def api_deps() -> api.Deps:
    return api.Deps(
        db=db, current_alerts=current_alerts,
        source_name=lambda lang: alerts.source_name(None, lang),
        schedule_text=schedule_text, stats_text=stats_text, describe=describe,
        map_png=map_png, map24_png=map24_png, map_gif=history_gif, map24_types=map24_types,
        power_name=power_name, power_oblast=power_oblast,
        options=app_options, queues=source_queues, change=app_change, raions=app_raions,
        svet=app_svet, push_on=fcm is not None,
        push_probe=push_probe,
        version=config.BOT_VERSION, funnel=bool(config.API_FUNNEL_URL), linked=app_linked,
        logout=app_logout, funnel_actions=config.API_FUNNEL_ACTIONS,
    )


@dp.message(F.chat.type == "private")
async def fallback(m: Message):
    # любое непонятное сообщение в личке возвращает кнопки меню
    await reply(m, T(lang_of(m.chat.id), "menu_below"))


def stuck_loops(mono: float | None = None) -> list[str]:
    """Фоновые циклы, которые давно не отмечались (дольше двух своих периодов и минуты)."""
    mono = time.monotonic() if mono is None else mono
    return [name for name, period in LOOP_PERIOD.items() if mono - beats.get(name, STARTED) > 2 * period() + 60]


async def send_heartbeat(session: aiohttp.ClientSession, url: str, stuck: list[str]) -> bool:
    """Один сигнал пульса. Все циклы живы — GET url; какой-то завис — POST url/fail с их названиями."""
    timeout = aiohttp.ClientTimeout(total=10)
    if stuck:
        async with session.post(url + "/fail", data=("stuck: " + ", ".join(stuck)).encode(),
                                timeout=timeout) as r:
            return r.status < 400
    async with session.get(url, timeout=timeout) as r:
        return r.status < 400


async def heartbeat_loop():
    """Внешний пульс: если бот завис целиком или у него встал фоновый цикл, внешний сервис
    (healthchecks.io) сам напишет владельцу. Адрес в лог не пишем: по нему можно слать сигналы."""
    if not config.HEALTHCHECK_URL:
        return
    ok_before = None
    while True:
        stuck = stuck_loops()
        try:
            ok = await send_heartbeat(http, config.HEALTHCHECK_URL, stuck)
        except Exception as e:  # noqa: BLE001
            ok = False
            if ok_before is not False:
                log.warning("heartbeat: %s", type(e).__name__)
        if ok != ok_before:
            log.info("heartbeat: %s%s", "ok" if ok else "fail", f" (stuck: {', '.join(stuck)})" if stuck else "")
            ok_before = ok
        await asyncio.sleep(config.HEALTHCHECK_INTERVAL)


_fallback_since: float | None = None   # с какого момента тревоги идут с запасного источника


def selfcheck_data(now: float | None = None, mono: float | None = None) -> dict:
    """Снимок для внешнего мониторинга (data/health.json) — из того же, что /ping, без запросов."""
    global _fallback_since
    mono = time.monotonic() if mono is None else mono
    chain = config.ALERTS_CHAIN
    if alerts.current_source() == chain[0]:
        _fallback_since = None
    elif _fallback_since is None:
        _fallback_since = mono
    errs = {alerts.source_name(s): p.err for s, p in alerts.probes.items() if not p.ok and p.err}
    used = db.used_sources() & POWER_SOURCES.keys()
    return selfcheck.build(
        time.time() if now is None else now, stuck_loops(mono),
        mono - (last_alerts_at or STARTED), alerts.poll_seconds(),
        alerts.source_name(), alerts.source_name(chain[0]), errs,
        {POWER_SOURCES[s][0]: power_problem.get(s) for s in used},
        mono - _fallback_since if _fallback_since is not None else 0)


async def selfcheck_loop():
    """Пишет data/health.json для HEALTHCHECK контейнера (его читает Monitor-bot).
    Перестал писать — файл стареет, и healthcheck сам считает бота зависшим."""
    was = None
    while True:
        try:
            data = selfcheck_data()
            await asyncio.to_thread(selfcheck.write, data)
            if data["problems"] != was:
                if data["problems"]:
                    log.warning("selfcheck: %s", "; ".join(data["problems"]))
                elif was:
                    log.info("selfcheck: ok")
                was = data["problems"]
        except Exception as e:  # noqa: BLE001
            log.warning("selfcheck: %s", alerts.err_text(e))
        await asyncio.sleep(selfcheck.WRITE_EVERY)


# ---------- запуск ----------
async def supervise(loop_fn):
    """Перезапускает фоновый цикл после неожиданной ошибки. Без этого задача
    тихо умирает (её никто не ждёт), и, например, напоминания перестают
    приходить до перезапуска контейнера."""
    name = getattr(loop_fn, "__name__", "loop")
    while True:
        try:
            await loop_fn()
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("%s упал, перезапуск через 30 с", name)
            await asyncio.sleep(30)


COMMANDS = ("start", "status", "map", "map24", "svet", "stats", "settings", "lang", "ping", "help")


async def set_commands():
    """Меню команд Telegram: по умолчанию украинское, для русскоязычного Telegram — русское."""
    for lang in i18n.TEXTS:
        cmds = [BotCommand(command=c, description=T(lang, f"cmd_{c}")) for c in COMMANDS]
        try:
            await bot.set_my_commands(cmds, language_code=None if lang == i18n.DEFAULT else lang)
        except Exception as e:  # noqa: BLE001 — меню останется прежним, запуску бота это не мешает
            log.warning("меню команд (%s) не обновлено: %s", lang, e)


async def main():
    global db, bot, http
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.BOT_TOKEN:
        raise SystemExit("Задай BOT_TOKEN в .env")
    db = DB()
    db.rekey_open_alerts(alerts.alert_key)   # ключ тревоги теперь с областью
    saved = db.setting("alerts_first")   # выбор из бота важнее ALERTS_SOURCE в .env
    if saved in config.SOURCES:
        alerts.set_first(saved)
    log.info("Источник тревог: %s (цепочка: %s)", alerts.source_name(),
             " → ".join(alerts.source_name(s) for s in config.ALERTS_CHAIN))
    bot = Bot(config.BOT_TOKEN)
    http = aiohttp.ClientSession()
    await set_commands()
    app_chats.update(db.app_chats())
    resume_deletes()   # QR-коды, которые не успели удалить до перезапуска
    global fcm
    if config.FCM_KEY_FILE:
        try:
            fcm = push.FCM.from_file(config.FCM_KEY_FILE)
            log.info("push в приложение включён (Firebase %s)", fcm.project)
        except Exception as e:  # noqa: BLE001
            log.warning("push выключен: ключ %s не прочитан: %s", config.FCM_KEY_FILE, e)
    api_runner = await api.start(api_deps(), config.API_HOST, config.API_PORT) if config.API_PORT else None
    loops = [power_loop, reminder_loop, summary_loop, alerts_loop, backup_loop, heartbeat_loop, selfcheck_loop]
    tasks = [asyncio.create_task(supervise(f)) for f in loops]
    try:
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()
        await finish_sending()
        if api_runner:
            await api_runner.cleanup()
        await http.close()
        await bot.session.close()
