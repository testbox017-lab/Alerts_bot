"""HTTP API для приложений (Android и Windows).

Работает в том же процессе, что и бот (aiohttp), и включается только переменной
API_PORT. Наружу порт не открывается: контейнер слушает его на 127.0.0.1 сервера,
а в приватную сеть Tailscale его пересылает `tailscale serve` (см. README).

Для приложения «Funnel» (без Tailscale на телефоне) тот же порт публикует в интернет
`tailscale funnel` (HTTPS). Такие запросы tailscaled помечает заголовком
Tailscale-Funnel-Request: ?1 (подделанный снаружи он стирает) и пишет адрес клиента
в X-Forwarded-For. Для них: без API_FUNNEL_URL — 403; ограничение частоты на адрес
клиента; токен из QR работает только для обмена (POST /api/v1/link) и только
LINK_TTL секунд после /app add; токен телефона, подключённого по Tailscale, через Funnel
не принимается (app_devices.via).

Каждый запрос — с заголовком «Authorization: Bearer <токен устройства>». Токен
выдаёт бот командой /app add <имя> (QR-код), в базе лежит только его sha256.
Устройство видит данные одного чата — того, где его добавили. Менять настройки чата
(POST /api/v1/settings) может только телефон с уровнем full (/app full <имя>);
итог изменения бот присылает в чат.

Все данные берутся из того же, что видит бот: последний снимок тревог alerts_loop,
кэш графиков в базе, журнал тревог. Новых запросов к источникам API не делает.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from aiohttp import web

from . import alerts, applink, i18n, places, power, regions
from .config import TZ
from .db import DB, Sub

log = logging.getLogger("bot.api")

API_VERSION = 1
SEEN_EVERY = 60          # last_seen устройства пишем в базу не чаще раза в минуту
FAIL_LIMIT = 20          # неверных токенов с одного адреса за FAIL_WINDOW — дальше 429
FAIL_WINDOW = 600
LINK_REPEAT = 60         # столько секунд повтор обмена с того же адреса отдаёт тот же токен
PROBE_EVERY = 5          # проверка push из приложения — не чаще раза в столько секунд на телефон
PROBE_DELAY_MAX = 60     # отложенная проверка (успеть заблокировать телефон), с
PUBLIC_RATE = 120        # запросов в минуту с одного адреса через Funnel — дальше 429
FUNNEL_HEADER = "Tailscale-Funnel-Request"
EVENTS_PAGE = 50         # сообщений в одном ответе /events
EVENTS_WAIT_MAX = 25     # столько секунд /events может ждать новое сообщение, с
EVENTS_STEP = 1.0        # как часто при этом смотреть в базу, с
STOP_WAIT = 2.0          # остановка бота не ждёт таких запросов дольше, с
TRACK_MAX = 5000         # сколько адресов помнить для ограничений (защита памяти)


@dataclass
class Deps:
    """То, что API берёт у бота (main.py). В тестах — подделки."""
    db: DB
    current_alerts: Callable[[], Awaitable[dict]]
    source_name: Callable[[str | None], str]
    schedule_text: Callable[[Sub], str]
    stats_text: Callable[[Sub, int], str]
    describe: Callable[[Sub], str]
    map_png: Callable[[Sub], Awaitable[bytes]]
    map24_png: Callable[[Sub, str | None], Awaitable[bytes]]
    power_name: Callable[[str], str]
    power_oblast: Callable[[str, str | None], str]
    options: Callable[[str | None], dict] = lambda lang: {}
    map_gif: Callable[[Sub], Awaitable[bytes]] | None = None    # карта по часам за сутки
    map24_types: Callable[[], list[str]] = list                 # какие типы тревог были за сутки
    queues: Callable[[str], Awaitable[list[str]]] | None = None
    change: Callable[[Sub, dict, str], Awaitable[Sub]] | None = None
    raions: Callable[[str], Awaitable[list[dict] | None]] | None = None    # районы и громады области
    svet: Callable[[Sub, dict, str], None] | None = None                   # ручная правка графика (/svet)
    push_on: bool = False            # на сервере задан ключ Firebase
    push_probe: Callable[[dict, str, int], Awaitable[str]] | None = None   # проверка push: телефон, id, пауза
    version: str = "dev"
    funnel: bool = False             # задан API_FUNNEL_URL: запросы через Funnel разрешены
    funnel_actions: bool = True      # менять настройки можно и телефонам, подключённым через интернет
    logout: Callable[[dict], None] | None = None       # телефон вышел из аккаунта: сообщить в чат
    linked: Callable[[int, int], None] | None = None   # телефон подключился: удалить QR (чат, сообщение)
    now: Callable[[], datetime] = lambda: datetime.now(TZ)


DEPS = web.AppKey("deps", Deps)
FAILS = web.AppKey("fails", dict)
HITS = web.AppKey("hits", dict)
RELINK = web.AppKey("relink", dict)
PROBES = web.AppKey("probes", dict)


def _err(status: int, code: str) -> web.Response:
    return web.json_response({"error": code}, status=status)


def is_funnel(request: web.Request) -> bool:
    return request.headers.get(FUNNEL_HEADER) == "?1"


def access_path(request: web.Request) -> str:
    """Как телефон пришёл: "web" — по HTTPS-адресу .ts.net (Funnel; с включённым Tailscale —
    через tailnet, но тоже через tailscaled, он ставит X-Forwarded-Host), "net" — прямо на порт API."""
    return "web" if is_funnel(request) or "X-Forwarded-Host" in request.headers else "net"


def client_ip(request: web.Request) -> str:
    """Адрес клиента. Через Funnel все запросы приходят от tailscaled, настоящий адрес —
    в X-Forwarded-For (tailscaled его перезаписывает, клиент подделать не может)."""
    if is_funnel(request):
        fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        if fwd:
            return fwd
    return request.remote or "?"


def _recent(track: dict[str, list[float]], ip: str, now: float, window: float) -> list[float]:
    if len(track) > TRACK_MAX:      # много адресов — забываем тех, кто давно не приходил
        for k in [k for k, v in track.items() if not v or now - v[-1] >= window]:
            del track[k]
    return [t for t in track.get(ip, []) if now - t < window]


@web.middleware
async def auth(request: web.Request, handler):
    deps: Deps = request.app[DEPS]
    funnel = is_funnel(request)
    if funnel and not deps.funnel:
        return _err(403, "funnel_off")
    ip = client_ip(request)
    now = time.monotonic()
    if funnel:
        hits: dict[str, list[float]] = request.app[HITS]
        recent_hits = _recent(hits, ip, now, 60)
        if len(recent_hits) >= PUBLIC_RATE:
            hits[ip] = recent_hits
            return _err(429, "too_many_requests")
        recent_hits.append(now)
        hits[ip] = recent_hits
    if request.path in ("/api/v1/health",):
        return await handler(request)
    fails: dict[str, list[float]] = request.app[FAILS]
    recent = _recent(fails, ip, now, FAIL_WINDOW)
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    hashed = applink.token_hash(token) if token else ""
    if request.path == "/api/v1/link" and token:
        # ответ на обмен не дошёл до телефона, и он повторил запрос: отдаём тот же токен
        done = _relinked(request.app[RELINK], hashed, ip, now)
        if done and deps.db.app_by_hash(applink.token_hash(done)):
            return web.json_response({"token": done})
    dev = deps.db.app_by_hash(hashed) if token else None
    path = access_path(request)
    wall = time.time()
    if dev is not None and not dev["linked"] and funnel:
        # токен из QR через интернет: только обмен на постоянный и только вскоре после /app add
        if request.path != "/api/v1/link":
            return _err(401, "link_required")
        if wall - dev["created"] > applink.LINK_TTL:
            dev = None
    if dev is not None and funnel and dev["via"] == "net":
        dev = None      # токен основного приложения (Tailscale) из интернета не действует
    if dev is None:
        # верный токен проходит и с адреса, где до этого много ошибались, — иначе телефон с
        # отозванным токеном закрыл бы дорогу новому QR; паузу получают только неверные
        if len(recent) >= FAIL_LIMIT:
            fails[ip] = recent
            return _err(429, "too_many_attempts")
        recent.append(now)
        fails[ip] = recent
        if len(recent) == FAIL_LIMIT:
            log.warning("API: %s неверных токенов с %s — пауза %s мин", FAIL_LIMIT, ip, FAIL_WINDOW // 60)
        return _err(401, "bad_token")
    fails.pop(ip, None)
    sub = deps.db.get(dev["chat_id"])
    if sub is None:
        return _err(404, "chat_not_set_up")
    if dev["via"] is None:      # путь первого запроса; у подключённых раньше — при первом после обновления
        deps.db.app_via(dev["id"], path)
        dev["via"] = path
    if not dev["last_seen"] or wall - dev["last_seen"] >= SEEN_EVERY:
        deps.db.app_seen(dev["id"], wall)
    request["device"], request["sub"], request["token"] = dev, sub, token
    return await handler(request)


def _relinked(done: dict[str, tuple[str, str, float]], hashed: str, ip: str, now: float) -> str | None:
    """Постоянный токен, который этому же адресу уже выдали вместо токена из QR за LINK_REPEAT с."""
    for k in [k for k, v in done.items() if now - v[2] >= LINK_REPEAT]:
        del done[k]
    token, was_ip, _ = done.get(hashed, (None, None, 0.0))
    return token if was_ip == ip else None


def can_edit(deps: Deps, dev: dict) -> bool:
    return (dev["level"] == "full" and deps.change is not None
            and (deps.funnel_actions or dev["via"] != "web"))


# ---------- данные (чистые функции, проверяются тестами) ----------

def alert_item(a: dict, lang: str | None) -> dict:
    typ = a.get("alert_type")
    return {
        "key": alerts.alert_key(a),
        "oblast": a.get("location_oblast"),
        "oblast_name": i18n.oblast(a.get("location_oblast") or "", lang),
        "title": a.get("location_title"),
        "raion": a.get("location_raion"),
        "place": alerts.place(a, False, lang),
        "type": typ,
        "type_name": i18n.t(lang, typ) if typ in alerts.ALERT_TYPES else (typ or i18n.t(lang, "alert_other")),
        "level": "whole" if alerts.is_whole_oblast(a) else "part",
        "started_at": a.get("started_at"),
    }


def my_alerts(cur: dict, sub: Sub) -> list[dict]:
    return [a for a in cur.values() if alerts.matches(a, sub.oblast, sub.raion)]


def power_queues(deps: Deps, sub: Sub, from_day: str, days: set[str] | None = None) -> list[dict]:
    """Графики всех очередей чата: [{src, oblast, name, queue, days: {день: [[c, до], ...]}}]."""
    manual_days = set(deps.db.overrides(sub.chat_id))
    out = []
    for (src, q), by_day in deps.db.schedules_for(sub, from_day).items():
        if days is not None:
            by_day = {d: iv for d, iv in by_day.items() if d in days}
        main = src in ("", sub.main_power)
        out.append({
            "src": src or None,
            "oblast": deps.power_oblast(src, sub.lang) if src else None,
            "name": deps.power_name(src) if src else None,
            "queue": q or None,
            "days": {d: [list(x) for x in iv] for d, iv in by_day.items()},
            "manual": sorted(d for d in by_day if main and d in manual_days),
            "main": main,       # на очереди главной области действуют ручные правки
            # постоянный график для справки (Херсон): когда его применяют, неизвестно
            "reference": bool(src) and regions.is_static(src),
        })
    return out


def power_now(queues: list[dict], now: datetime) -> list[dict]:
    """По каждой очереди: сейчас без света или нет, ближайшее отключение и включение."""
    res = []
    for q in queues:
        periods = power.outage_periods({d: [tuple(x) for x in iv] for d, iv in q["days"].items()})
        off_now = next(((s, e) for s, e in periods if s <= now < e), None)
        nxt = next(((s, e) for s, e in periods if s > now), None)
        res.append({
            "src": q["src"], "queue": q["queue"], "oblast": q["oblast"],
            "off_now": off_now is not None,
            "on_at": off_now[1].isoformat() if off_now else None,
            "next_off": nxt[0].isoformat() if nxt else None,
            "next_on": nxt[1].isoformat() if nxt else None,
        })
    return res


def settings_data(deps: Deps, sub: Sub) -> dict:
    return {
        "oblasts": sub.oblasts,
        "raion": sub.raion,
        "raions": places.picked(sub.raion),
        "raion_typed": places.typed(sub.raion),
        "power": sub.power_queues,
        "remind": sub.remind,
        "remind_up": sub.remind_back,
        "summary": sub.summary,
        "quiet": sub.quiet,
        "lang": i18n.norm(sub.lang),
        "mute": sorted(sub.muted),
        "text": deps.describe(sub),
    }


# ---------- обработчики ----------

async def h_health(request: web.Request):
    return web.json_response({"ok": True, "api": API_VERSION})


async def h_me(request: web.Request):
    deps: Deps = request.app[DEPS]
    dev, sub = request["device"], request["sub"]
    return web.json_response({
        "api": API_VERSION, "version": deps.version, "push": deps.push_on,
        "device": dev["name"], "level": "full" if can_edit(deps, dev) else "read",
        "chat": {"id": sub.chat_id, "title": sub.title}, "lang": i18n.norm(sub.lang),
    })


async def _alerts_payload(deps: Deps, sub: Sub) -> dict:
    lang = sub.lang
    try:
        cur = await deps.current_alerts()
    except Exception as e:  # noqa: BLE001
        return {"error": alerts.err_text(e), "items": [], "text": i18n.t(lang, "alerts_api_error",
                                                                         x=alerts.err_text(e))}
    mine = my_alerts(cur, sub)
    text = alerts.fmt_list(mine, sub.oblasts, lang) if mine else i18n.t(lang, "no_alerts")
    if not sub.oblasts:
        text = i18n.t(lang, "need_oblast")
    return {"items": [alert_item(a, lang) for a in alerts.in_order(mine, sub.oblasts)], "text": text,
            "source": deps.source_name(lang)}


async def h_alerts(request: web.Request):
    deps: Deps = request.app[DEPS]
    return web.json_response(await _alerts_payload(deps, request["sub"]))


async def h_power(request: web.Request):
    deps: Deps = request.app[DEPS]
    sub: Sub = request["sub"]
    now = deps.now()
    today = now.date().isoformat()
    which = request.query.get("day", "all")
    days = {"today": {today}, "tomorrow": {(now.date() + timedelta(days=1)).isoformat()}}.get(which)
    return web.json_response({"queues": power_queues(deps, sub, today, days),
                              "text": deps.schedule_text(sub),
                              "edit": deps.svet is not None and can_edit(deps, request["device"])})


async def h_summary(request: web.Request):
    deps: Deps = request.app[DEPS]
    sub: Sub = request["sub"]
    now = deps.now()
    queues = power_queues(deps, sub, now.date().isoformat())
    return web.json_response({
        "alerts": await _alerts_payload(deps, sub),
        "power": power_now(queues, now),
        "time": now.isoformat(),
    })


async def h_stats(request: web.Request):
    deps: Deps = request.app[DEPS]
    days = 7 if request.query.get("days") == "7" else 1
    return web.json_response({"days": days, "text": deps.stats_text(request["sub"], days)})


async def h_settings(request: web.Request):
    return web.json_response(settings_data(request.app[DEPS], request["sub"]))


async def h_messages(request: web.Request):
    deps: Deps = request.app[DEPS]
    try:
        after = max(0, int(request.query.get("after", "0")))
        limit = min(applink.MSG_KEEP, max(1, int(request.query.get("limit", "100"))))
    except ValueError:
        return _err(400, "bad_params")
    return web.json_response({"items": deps.db.app_msgs(request["sub"].chat_id, after, limit)})


def event_item(m: dict) -> dict:
    head, _, rest = m["text"].strip().partition("\n")
    return {"id": m["id"], "ts": m["ts"], "cat": m["kind"] or "alert", "head": head, "text": rest.strip(),
            "key": m["key"] or "", "silent": m["silent"]}


async def h_events(request: web.Request):
    """Лента для приложения на ПК: у Windows нет push, приложение спрашивает само. Сообщения новее after по
    возрастанию номера; без after — только номер последнего. wait — сколько секунд ждать, пока новое не появится:
    так тревога приходит на ПК почти сразу, а не через полминуты. after больше последнего (базу завели заново) —
    reset: приложение начинает с last."""
    deps: Deps = request.app[DEPS]
    dev = request["device"]
    try:
        after = int(request.query["after"]) if "after" in request.query else None
        wait = min(EVENTS_WAIT_MAX, max(0, int(request.query.get("wait", "0"))))
    except ValueError:
        return _err(400, "bad_params")
    chat = dev["chat_id"]
    last = deps.db.app_last_msg(chat)
    if after is None or after < 0 or after > last:
        return web.json_response({"events": [], "last": last, "more": False, "reset": after is not None})
    until = time.monotonic() + wait
    while last <= after and time.monotonic() < until:
        await asyncio.sleep(EVENTS_STEP)
        if deps.db.app_by_hash(applink.token_hash(request["token"])) is None:
            return _err(401, "bad_token")       # пока ждали, ПК отключили
        last = deps.db.app_last_msg(chat)
    rows = deps.db.app_events(chat, after, EVENTS_PAGE + 1)
    page = rows[:EVENTS_PAGE]
    return web.json_response({"events": [event_item(m) for m in page], "last": max(last, after),
                              "more": len(rows) > EVENTS_PAGE, "reset": False})


async def h_options(request: web.Request):
    return web.json_response(request.app[DEPS].options(request["sub"].lang))


async def h_queues(request: web.Request):
    deps: Deps = request.app[DEPS]
    src = request.query.get("src", "")
    if deps.queues is None or src not in {p["src"] for p in deps.options(None).get("power", [])}:
        return _err(400, "bad_src")
    return web.json_response({"src": src, "queues": await deps.queues(src)})


async def h_raions(request: web.Request):
    deps: Deps = request.app[DEPS]
    oblast = request.query.get("oblast", "")
    if deps.raions is None or oblast not in {o["id"] for o in deps.options(None).get("oblasts", [])}:
        return _err(400, "bad_oblast")
    items = await deps.raions(oblast)
    if items is None:
        return _err(503, "no_regions")
    return web.json_response({"oblast": oblast, "raions": items})


async def h_svet_post(request: web.Request):
    """Ручная правка графика на сегодня или завтра; в ответ — график, как GET /power."""
    deps: Deps = request.app[DEPS]
    if not can_edit(deps, request["device"]):
        return _err(403, "read_only")
    if deps.svet is None:
        return _err(404, "not_found")
    try:
        body = await request.json()
    except ValueError:
        return _err(400, "bad_json")
    try:
        deps.svet(request["sub"], body, request["device"]["name"])
    except ValueError as e:
        return _err(400, str(e))
    return await h_power(request)


async def h_link(request: web.Request):
    """Обмен токена из QR на постоянный: QR-код (и его фото) после этого ничего не открывает.
    Уже обменянный токен возвращается как есть, а повтор со старым токеном с того же адреса
    в течение LINK_REPEAT с — с тем же новым (см. auth): повтор запроса безопасен."""
    dev = request["device"]
    if dev["linked"]:
        return web.json_response({"token": request["token"]})
    deps: Deps = request.app[DEPS]
    token = applink.new_token()
    deps.db.app_relink(dev["id"], applink.token_hash(token))
    request.app[RELINK][applink.token_hash(request["token"])] = (token, client_ip(request), time.monotonic())
    if dev.get("qr_msg") and deps.linked:
        deps.linked(dev["chat_id"], dev["qr_msg"])   # QR больше не нужен — убрать из чата сразу
    return web.json_response({"token": token})


async def h_fcm(request: web.Request):
    """Телефон сообщает свой токен FCM (null — не присылать push, например при выходе)."""
    deps: Deps = request.app[DEPS]
    try:
        token = (await request.json()).get("token")
    except (ValueError, AttributeError):
        return _err(400, "bad_json")
    if token is not None and (not isinstance(token, str) or not 20 <= len(token) <= 4096):
        return _err(400, "bad_token_format")
    deps.db.app_fcm(request["device"]["id"], token)
    return web.json_response({"ok": True, "push": deps.push_on})


async def h_push_test(request: web.Request):
    """«Проверить push» в приложении: пробный push только на этот телефон (любой уровень доступа).
    id — метка проверки: телефон по ней считает, за сколько push дошёл; delay — через сколько секунд слать."""
    deps: Deps = request.app[DEPS]
    try:
        body = await request.json()
        probe, delay = str(body["id"]), int(body.get("delay") or 0)
    except (ValueError, KeyError, TypeError, AttributeError):
        return _err(400, "bad_json")
    if not 1 <= len(probe) <= 64 or not 0 <= delay <= PROBE_DELAY_MAX:
        return _err(400, "bad_value")
    dev = request["device"]
    if not deps.push_on or deps.push_probe is None or not dev.get("fcm"):
        return _err(409, "no_push")
    probes, now = request.app[PROBES], time.monotonic()
    if now - probes.get(dev["id"], -PROBE_EVERY) < PROBE_EVERY:
        return _err(429, "too_many_requests")
    probes[dev["id"]] = now
    res = await deps.push_probe(dev, probe, delay)
    if res == "gone":
        return _err(409, "no_push")
    return web.json_response({"ok": True}) if res == "ok" else _err(502, "push_failed")


async def h_logout(request: web.Request):
    """«Вийти з акаунта» в приложении: токен телефона больше не действует (как /app revoke)."""
    deps: Deps = request.app[DEPS]
    dev = request["device"]
    deps.db.app_revoke(dev["chat_id"], dev["name"])
    if deps.logout:
        deps.logout(dev)
    return web.json_response({"ok": True})


async def h_settings_post(request: web.Request):
    deps: Deps = request.app[DEPS]
    dev, sub = request["device"], request["sub"]
    if not can_edit(deps, dev):
        return _err(403, "read_only")
    try:
        body = await request.json()
    except ValueError:
        return _err(400, "bad_json")
    try:
        new = await deps.change(sub, body, dev["name"])
    except ValueError as e:
        return _err(400, str(e))
    return web.json_response(settings_data(deps, new))


async def _image(make: Awaitable[bytes], content_type: str = "image/png") -> web.Response:
    try:
        data = await make
    except Exception as e:  # noqa: BLE001
        log.warning("api: карта не нарисовалась: %s", alerts.err_text(e))
        return _err(503, "map_unavailable")
    return web.Response(body=data, content_type=content_type, headers={"Cache-Control": "no-store"})


async def h_map(request: web.Request):
    return await _image(request.app[DEPS].map_png(request["sub"]))


async def h_map24(request: web.Request):
    typ = request.query.get("type")
    return await _image(request.app[DEPS].map24_png(request["sub"], typ if typ in alerts.ALERT_TYPES else None))


async def h_map24_types(request: web.Request):
    """Типы тревог за последние сутки по всей Украине — для выбора типа на карте за сутки."""
    lang = request["sub"].lang
    return web.json_response({"types": [{"id": t, "name": i18n.t(lang, t)}
                                        for t in request.app[DEPS].map24_types()]})


async def h_map_gif(request: web.Request):
    deps: Deps = request.app[DEPS]
    if deps.map_gif is None:
        return _err(404, "not_found")
    return await _image(deps.map_gif(request["sub"]), "image/gif")


def make_app(deps: Deps) -> web.Application:
    app = web.Application(middlewares=[auth])
    app[DEPS] = deps
    app[FAILS] = {}
    app[HITS] = {}
    app[RELINK] = {}
    app[PROBES] = {}
    app.router.add_get("/api/v1/health", h_health)
    app.router.add_get("/api/v1/me", h_me)
    app.router.add_get("/api/v1/summary", h_summary)
    app.router.add_get("/api/v1/alerts", h_alerts)
    app.router.add_get("/api/v1/power", h_power)
    app.router.add_get("/api/v1/stats", h_stats)
    app.router.add_get("/api/v1/settings", h_settings)
    app.router.add_post("/api/v1/settings", h_settings_post)
    app.router.add_get("/api/v1/options", h_options)
    app.router.add_post("/api/v1/link", h_link)
    app.router.add_post("/api/v1/fcm", h_fcm)
    app.router.add_post("/api/v1/push/test", h_push_test)
    app.router.add_post("/api/v1/logout", h_logout)
    app.router.add_get("/api/v1/queues", h_queues)
    app.router.add_get("/api/v1/raions", h_raions)
    app.router.add_post("/api/v1/svet", h_svet_post)
    app.router.add_get("/api/v1/messages", h_messages)
    app.router.add_get("/api/v1/events", h_events)
    app.router.add_get("/api/v1/map.png", h_map)
    app.router.add_get("/api/v1/map24.png", h_map24)
    app.router.add_get("/api/v1/map24/types", h_map24_types)
    app.router.add_get("/api/v1/map.gif", h_map_gif)
    return app


async def start(deps: Deps, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(make_app(deps), access_log=None, shutdown_timeout=STOP_WAIT)   # токены в лог не пишем
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info("API приложения слушает %s:%s", host, port)
    return runner
